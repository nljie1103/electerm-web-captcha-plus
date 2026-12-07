import React, {useState,useEffect} from 'react'
import {createRoot} from 'react-dom/client'
import {setHost} from '../ui/host.js'
import styles from '../ui/login.css'
import CaptchaGroup from '../ui/captcha-group.jsx'
import useCaptchaVerification from '../ui/use-captcha-verification.js'
const base=location.pathname.split('/api/login/captcha-test/')[0]
const url=path=>location.origin+base+path
let nonce, parentOrigin, seq=0
const pending=new Map()
function request(path,options){
  const body=JSON.parse(options.body)
  const id=++seq
  return new Promise((resolve,reject)=>{
    const timeout=setTimeout(()=>{pending.delete(id);reject(new Error('Test timed out'))},20000)
    pending.set(id,{resolve,reject,timeout})
    parent.postMessage({kind:'captcha-test-request',nonce,id,body},parentOrigin)
  })
}
function Input(props){return <input {...props}/>}
function Button({children,htmlType,type,size,icon,...props}){return <button type={htmlType||'button'} {...props}>{icon}{children}</button>}
setHost({React,Input,Button,url})
function Test({challenge,lang}){
  const [answers,setAnswers]=useState({})
  const [message,setMessage]=useState('')
  const [done,setDone]=useState(false)
  const [submitting,setSubmitting]=useState(false)
  const progress=useCaptchaVerification(challenge,answers,setAnswers,()=>setMessage(lang==='zh'?'验证失败，请重新测试':'Verification failed; start a new test'),()=>setMessage(lang==='zh'?'已过期，请重新测试':'Expired; start a new test'),url,request)
  async function finish(){
    if(!progress.receipt||submitting||done)return
    setSubmitting(true)
    try{
      const result=await request('',{body:JSON.stringify({action:'finish',captchaId:challenge.id,captchaReceipt:progress.receipt})})
      if(!result.ok||!(await result.json()).verified)throw new Error()
      setDone(true);setMessage(lang==='zh'?'服务端验证通过（未修改登录策略）':'Server verification passed (login policy unchanged)')
    }catch{setMessage(lang==='zh'?'服务端验证失败，请重新测试':'Server verification failed; start a new test')}finally{setSubmitting(false)}
  }
  return <div style={{display:'grid',gap:10}}>{!done&&<CaptchaGroup challenge={challenge} answers={answers} setAnswers={setAnswers} lang={lang} labels={{refreshCaptcha:lang==='zh'?'刷新验证码':'Refresh verification'}} mode='light' test progress={progress} disabled={submitting} onRefresh={()=>setMessage(lang==='zh'?'请重新测试':'Start a new test')} onError={()=>setMessage(lang==='zh'?'验证失败':'Verification failed')}/>}<Button disabled={!progress.receipt||done||submitting} onClick={finish}>{lang==='zh'?'测试服务端验证':'Verify provider response'}</Button><p role='status'>{message}</p></div>
}
const style=document.createElement('style');style.textContent=styles;document.head.append(style)
const root=createRoot(document.getElementById('root'))
window.addEventListener('message',e=>{
  if(e.source!==parent||e.origin!==location.origin)return
  const m=e.data
  if(m?.kind==='captcha-test-init'&&!nonce&&typeof m.nonce==='string'){
    const parts=m.challenge?.type==='multiple'?m.challenge.challenges:[m.challenge]
    if(location.pathname.endsWith('/local.html')&&!parts.every(p=>p&&['image','slider','altcha','tianai'].includes(p.type)))return
    nonce=m.nonce;parentOrigin=e.origin
    root.render(<Test challenge={m.challenge} lang={m.lang}/>)
  }else if(m?.kind==='captcha-test-response'&&m.nonce===nonce){
    const entry=pending.get(m.id);if(!entry)return
    pending.delete(m.id);clearTimeout(entry.timeout)
    entry.resolve(new Response(JSON.stringify(m.data),{status:m.status,headers:m.headers||{}}))
  }
})
