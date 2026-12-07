import React,{useEffect,useRef} from 'react'
export default function NativeTestFrame({challenge,lang,revision}) {
  const frame=useRef(null)
  const nonce=useRef(Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16)).join('-'))
  const parts=challenge.type==='multiple'?challenge.challenges:[challenge]
  const local=parts.every(p=>['image','slider','altcha','tianai'].includes(p.type))
  const origin=local?location.origin:'null'
  useEffect(()=>{
    let disposed=false,busy=false
    const receive=async e=>{
      const m=e.data,child=frame.current?.contentWindow
      if(disposed||busy||e.source!==child||e.origin!==origin||m?.kind!=='captcha-test-request'||m.nonce!==nonce.current||!Number.isSafeInteger(m.id))return
      const b=m.body
      if(!b||typeof b!=='object')return
      const action=b.action==='verify'?'verify':b.action==='finish'?'finish':b.retryPart!==undefined?'retry':null
      if(!action)return
      const data={action,revision,captchaId:b.captchaId,...(action==='verify'?{part:b.part,partId:b.partId,proof:b.proof,waiting:b.waiting}:action==='retry'?{retryPart:b.retryPart}:{captchaReceipt:b.captchaReceipt})}
      busy=true
      let result={status:503,data:{}}
      try{
        const r=await fetch('api/test/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),cache:'no-store'})
        result={status:r.status,data:await r.json().catch(()=>({})),headers:{'Retry-After':r.headers.get('Retry-After')||''}}
      }catch{}finally{busy=false}
      if(!disposed&&frame.current?.contentWindow===child)child.postMessage({kind:'captcha-test-response',nonce:nonce.current,id:m.id,...result},'*')
    }
    window.addEventListener('message',receive)
    return()=>{disposed=true;window.removeEventListener('message',receive)}
  },[origin,revision])
  return <iframe ref={frame} className='captcha-test-frame' title={lang==='zh'?'验证码测试':'CAPTCHA test'} sandbox={local?'allow-scripts allow-same-origin':'allow-scripts'} src={'../api/login/captcha-test/'+(local?'local.html':'test-frame.html')} onLoad={()=>frame.current?.contentWindow?.postMessage({kind:'captcha-test-init',nonce:nonce.current,challenge,lang},'*')}/>
}
