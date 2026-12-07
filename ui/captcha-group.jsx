import React, { useState, useRef, Input, Button } from './host.js'
import AltchaCaptcha from './altcha-captcha.jsx'
import NativeCaptcha from './native-captcha.jsx'
import TencentCaptcha from './tencent-captcha.jsx'
import GeeTestCaptcha from './geetest-captcha.jsx'
import CloudCaptcha from './cloud-captcha.jsx'
import WaitingCard from './waiting-card.jsx'
import { turnstileErrorText } from './turnstile-errors.js'

export function captchaParts (challenge) {
  return !challenge || challenge.type === 'none' ? [] : challenge.type === 'multiple' ? challenge.challenges : [challenge]
}
export const answerKey = part => part.answerKey || part.type
export function partComplete (part, answers) {
  if (part.type === 'image') return typeof answers.image === 'string' && /^[A-HJ-NP-Z2-9]{5}$/i.test(answers.image)
  if (part.type === 'slider') return Number.isInteger(answers.slider) && answers.slider >= 0 && answers.slider <= part.width - part.pieceWidth
  return Object.hasOwn(answers, answerKey(part)) && !!answers[answerKey(part)] && typeof answers[answerKey(part)] === 'object'
}
const names = { image: ['Character CAPTCHA','字符验证码'], slider:['Slider','滑块'], altcha:['ALTCHA','ALTCHA'], tianai:['Tianai','天爱'], tencent:['Tencent Cloud','腾讯云'], geetest:['GeeTest GT4','极验 GT4'], turnstile:['Cloudflare Turnstile','Cloudflare Turnstile'], hcaptcha:['hCaptcha','hCaptcha'], recaptcha:['Google reCAPTCHA','Google reCAPTCHA'] }

function Slider ({part, value, setValue, lang, disabled}) {
  const frame=useRef(null)
  const drag=useRef(null)
  const max=part.width-part.pieceWidth
  const position=Number.isInteger(value)?value:0
  const clamp=n=>Math.max(0,Math.min(max,Math.round(n)))
  function move (e) {
    if(disabled||drag.current?.id!==e.pointerId)return
    const rect=frame.current.getBoundingClientRect()
    setValue(clamp((e.clientX-rect.left)*part.width/rect.width-drag.current.offset))
  }
  function start (e) {
    if(disabled||e.button!==0)return
    const rect=frame.current.getBoundingClientRect()
    drag.current={id:e.pointerId,offset:(e.clientX-rect.left)*part.width/rect.width-position}
    e.currentTarget.setPointerCapture(e.pointerId)
    e.preventDefault()
  }
  function end (e) {
    if(drag.current?.id!==e.pointerId)return
    move(e);drag.current=null
    if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId)
  }
  return <div style={{width:'100%',maxWidth:part.width,minWidth:0}}>
    <div ref={frame} style={{position:'relative',width:'100%',aspectRatio:part.width+'/'+part.height,overflow:'hidden',lineHeight:0}}>
      <img src={part.image} alt='' draggable={false} style={{width:'100%',height:'100%',display:'block',objectFit:'fill',pointerEvents:'none'}} />
      <img data-testid='slider-piece' src={part.piece} alt='' draggable={false} onPointerDown={start} onPointerMove={move} onPointerUp={end} onPointerCancel={()=>{drag.current=null}} style={{position:'absolute',left:(100*position/part.width)+'%',top:(100*part.top/part.height)+'%',width:(100*part.pieceWidth/part.width)+'%',height:(100*part.pieceHeight/part.height)+'%',maxWidth:'none',maxHeight:'none',touchAction:'none',cursor:disabled?'default':'grab',userSelect:'none'}} />
    </div>
    <input type='range' style={{width:'100%',touchAction:'pan-y',margin:'8px 0 0',accentColor:'#1677ff'}} aria-label={lang==='zh'?'滑动拼图至缺口':'Slide the puzzle piece into the gap'} min={0} max={max} step={1} value={position} disabled={disabled} onChange={e=>setValue(Number(e.target.value))}/>
    <small style={{opacity:.8}}>{lang==='zh'?'拖动拼图或下方滑杆，将拼图对准缺口后点击验证。':'Drag the piece or slider to the gap, then verify.'}</small>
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
      if(progress?.verified.includes(key))content=<WaitingCard type={part.type} lang={lang} state='verified'/>
      else if(progress?.pending===key||progress?.retrying===key)content=<WaitingCard type={part.type} lang={lang} state='loading'/>
      else if(progress?.failedParts?.includes(key)||part.deferred)content=<WaitingCard type={part.type} lang={lang} state={progress?.failedParts?.includes(key)?'failed':'waiting'} message={turnstileErrorText(progress?.partErrors?.[key],lang)} disabled={disabled||!!progress?.pending||!!progress?.retrying||progress?.retryAt>Date.now()} onClick={()=>{setDrafts(prev=>({...prev,[key]:undefined}));progress.retryPart(key)}}/>
      else if(part.type==='image')content=<><div style={{display:'flex',gap:8,alignItems:'center',width:'100%',maxWidth:330,justifySelf:'center'}}><Input aria-label={zh?'请输入图片中的字符':'Enter the characters in the image'} value={(progress?drafts[key]:answers[key])||''} autoComplete='off' maxLength={5} disabled={disabled} onChange={e=>progress?setDrafts(prev=>({...prev,[key]:e.target.value})):update(key,e.target.value)}/><img src={part.image} alt={name} style={{width:'42%',maxWidth:150,borderRadius:3}}/></div>{progress&&<Button disabled={disabled||!drafts[key]} onClick={()=>update(key,drafts[key])}>{zh?'验证':'Verify characters'}</Button>}</>
      else if(part.type==='slider')content=<><Slider part={part} lang={lang} disabled={disabled} value={progress?drafts[key]:answers[key]} setValue={v=>progress?setDrafts(prev=>({...prev,[key]:v})):update(key,v)}/>{progress&&<Button disabled={disabled||!partComplete(part,{slider:drafts[key]})} onClick={()=>update(key,drafts[key])}>{zh?'验证':'Verify slider'}</Button>}</>
      else if(part.type==='altcha')content=<AltchaCaptcha {...common}/>
      else if(part.type==='tencent')content=<TencentCaptcha {...common}/>
      else if(part.type==='geetest')content=<GeeTestCaptcha {...common}/>
      else if(part.type==='tianai')content=<CloudCaptcha {...common} onRefresh={()=>progress?.markPartFailed?.(key)} verified={false}/>
      else content=<NativeCaptcha {...common} mode={(document.querySelector('.login-page')?.dataset.theme||document.documentElement.dataset.theme)==='dark'?'dark':'light'}/>
      return <div key={part.id} style={{display:'grid',gap:6,width:'100%',minWidth:0}}><span style={{fontSize:12,opacity:.8}}>{name}{part.subtype?' · '+part.subtype:''}</span>{content}</div>
    })}
  </div>
}
