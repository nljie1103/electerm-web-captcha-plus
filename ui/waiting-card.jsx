import React, { assetUrl } from './host.js'

export default function WaitingCard ({ type, lang, state='waiting', disabled, onClick, message }) {
  const zh=lang==='zh'
  const label=state==='verified'?(zh?'验证成功':'Verified'):state==='loading'?(zh?'正在验证…':'Verifying…'):state==='failed'?(zh?'验证失败，点击重试':'Verification failed — retry'):(zh?'点击进行验证':'Click to verify')
  const color=state==='verified'?'#238636':state==='failed'?'#b42318':'currentColor'
  const actionable=state==='waiting'||state==='failed'
  const brand=({tianai:'TIANAI',slider:'CAPTCHA Plus',image:'CAPTCHA',altcha:'ALTCHA',tencent:'Tencent',geetest:'GeeTest',turnstile:'Turnstile',hcaptcha:'hCaptcha',recaptcha:'reCAPTCHA'})[type]||type
  return <button type='button' disabled={disabled||!actionable} onClick={onClick} aria-label={label} aria-live='polite' style={{font:'inherit',boxSizing:'border-box',display:'flex',alignItems:'center',gap:12,width:'100%',maxWidth:330,minHeight:72,justifySelf:'center',padding:'12px 14px',border:'1px solid rgba(128,128,128,.45)',borderRadius:6,background:'var(--main-light, rgba(128,128,128,.07))',color:'inherit',textAlign:'left',cursor:actionable&&!disabled?'pointer':'default'}}>
    <span aria-hidden='true' style={{flex:'0 0 29px',height:29,border:'2px solid '+color,borderRadius:state==='loading'?'50%':4,display:'grid',placeItems:'center',color,fontSize:22,lineHeight:1}}>{state==='verified'?'✓':state==='failed'?'!':state==='loading'?'…':''}</span>
    <span style={{flex:1,minWidth:0}}><span>{label}</span>{message&&<small style={{display:'block',opacity:.8,fontSize:11}}>{message}</small>}</span>
    <span style={{flex:'0 0 64px',display:'grid',justifyItems:'center',gap:3,fontSize:10,lineHeight:1.1,opacity:.85,textAlign:'center'}}>
      {type==='tianai'?<img src={assetUrl('images/logo.png')} width='30' height='30' alt=''/>:<svg width='28' height='30' viewBox='0 0 24 26' fill='none' stroke='currentColor' strokeWidth='1.5' aria-hidden='true'><path d='M12 2 3 6v7c0 5 4 8 9 11 5-3 9-6 9-11V6z'/><path d='m8 13 3 3 5-6'/></svg>}{brand}
    </span>
  </button>
}
