import { providers, providerFields, emailFields } from './fields.js'

const $ = id => document.getElementById(id)
let zh = !navigator.language.toLowerCase().startsWith('en')
let snapshot, patch = {}, selected = new Set(), restore = false, emailId = '', busy = false
let testFrame=null,testNonce=null,testRevision=null,testPending=false,testOrigin='null'
let enrollmentQr=''
let password = '', totpCode = '', emailCode = ''
const tr = (cn,en) => zh ? cn : en
const defaults = { TIANAI_TYPE: 'SLIDER', TIANAI_MODE:'random', MFA_MODE:'all', TENCENT_REGION:'cn' }
const effective = key => Object.hasOwn(patch,key) ? patch[key] : snapshot.settings[key] ?? defaults[key] ?? ''
const make = (tag, text) => { const el=document.createElement(tag); if(text!==undefined) el.textContent=text; return el }
function message (value, error=false) { $('notice').textContent=value; $('notice').classList.toggle('error',error) }
function clearProofs () { emailId='';emailCode='';$('codes').hidden=true; $('codes').textContent='' }
function mark (key,value) { if(key==='TOTP_SECRET')enrollmentQr='';patch[key]=value;restore=false;clearProofs();closeTest() }
function group (parent, title, body, open=false) {
  const node=make('details');node.open=open;node.append(make('summary',title),body);parent.append(node)
}
function field (parent,key,label,hint='',secret=false,choices) {
  const wrap=make('label');wrap.className='field';wrap.append(make('span',label))
  const input=make(choices?'select':'input');input.name=key
  if(choices)for(const [value,label] of choices){const option=make('option',label);option.value=value;input.append(option)}
  else {input.type=secret?'password':'text';input.autocomplete='off';input.maxLength=4096;input.placeholder=secret&&snapshot.configuredSecrets[key]?tr('已配置，留空保持原值','Configured; blank keeps existing value'):hint}
  input.value=secret?(patch[key]||''):effective(key)
  input.addEventListener('input',()=>{if(secret&&!input.value){delete patch[key];restore=false;clearProofs()}else mark(key,input.value)})
  wrap.append(input)
  if(secret&&snapshot.configuredSecrets[key]){
    wrap.append(make('small',tr('已保存密钥不会返回浏览器。','Stored secret is never returned to the browser.')))
    button(wrap,tr('清除已存密钥','Clear stored secret'),()=>{if(confirm(tr('保存后清除该密钥？','Clear this secret on save?'))){mark(key,'');input.value='';input.placeholder=tr('待清除','Pending removal')}})
  }
  parent.append(wrap);return input
}
function checkbox (parent,label,on,change) {
  const wrap=make('label');wrap.className='choice';const c=make('input');c.type='checkbox';c.checked=on;c.addEventListener('change',()=>change(c.checked));wrap.append(c,make('span',label));parent.append(wrap)
}
function proofField (parent,id,label,value,update,secret=false) {
  const wrap=make('label');wrap.className='field';wrap.append(make('span',label));const c=make('input');c.id=id;c.type=secret?'password':'text';c.autocomplete=secret?'current-password':'one-time-code';c.value=value;c.addEventListener('input',()=>update(c.value));wrap.append(c);parent.append(wrap)
}
function button (parent,label,click) {const b=make('button',label);b.type='button';b.addEventListener('click',click);parent.append(b);return b}
function closeTest(){
  testFrame?.remove();testFrame=null;testNonce=null;testRevision=null
  if($('testCancel'))$('testCancel').disabled=true
}
function render () {
  $('testTitle').textContent=tr('独立验证码测试','Independent CAPTCHA test')
  $('testHint').textContent=tr('测试已保存的单个厂商或当前组合，不会修改登录策略。请先保存更改。','Test a saved provider or the current combination without changing login policy. Save edits first.')
  $('testStart').textContent=tr('测试已保存验证码','Test saved CAPTCHA')
  $('testCancel').textContent=tr('结束测试','End test')
  const previous=$('testProvider').value
  $('testProvider').replaceChildren()
  for(const [id,en,cn] of [['','Current login combination','当前登录组合'],...providers]){const o=make('option',tr(cn,en));o.value=id;$('testProvider').append(o)}
  $('testProvider').value=previous
  $('testCancel').disabled=!testFrame

  document.documentElement.lang=zh?'zh-CN':'en'
  for(const [id,cn,en] of [['title','登录安全设置','Login security'],['captchaTitle','验证码','CAPTCHA providers'],['mfaTitle','二次验证','Two-factor verification'],['authTitle','保存与验证','Review and save'],['recoveryTitle','恢复码','Recovery codes'],['check','检查配置','Check configuration'],['save','保存配置','Save configuration'],['restore','恢复上一版','Restore previous'],['recovery','生成恢复码','Generate recovery codes']])$(id).textContent=tr(cn,en)
  $('language').textContent=zh?'English':'中文'
  $('captchaHint').textContent=tr('可同时启用多个验证码，所有选中项必须通过。厂商密钥在服务端加密保存。','Enable one or more providers; every selected provider must pass. Secrets are encrypted on the server.')
  $('activation').textContent=snapshot.restartRequired?tr('运行版本与保存版本不一致，请联系主机管理员。','Running revision differs from saved revision. Contact the host administrator.'):tr('保存后立即应用于新登录，现有登录会话不受影响。保留主机恢复权限。','Changes apply immediately to new logins; existing sessions are unaffected. Keep host recovery access.')
  $('recoveryHint').textContent=tr('启用 TOTP 后可生成一次性恢复码。新生成会使旧码失效。当前剩余：','After enabling TOTP, generate one-use recovery codes. New codes replace old ones. Remaining: ')+snapshot.recoveryCount
  $('guardTitle').textContent=tr('登录失败防护','Login failure protection')
  $('auditTitle').textContent=tr('安全审计','Security audit')
  $('audit').textContent=tr('刷新审计','Refresh audit')
  $('guard').replaceChildren()
  for(const [flag,prefix,action,cn,en] of [['ENABLE_LOGIN_IP_BAN','LOGIN_IP','BAN','单 IP 临时封禁','IP temporary ban'],['ENABLE_LOGIN_GLOBAL_PAUSE','LOGIN_GLOBAL','PAUSE','全局暂停登录','Global login pause']]){
    checkbox($('guard'),tr(cn,en),effective(flag)==='1',on=>mark(flag,on?'1':'0'))
    const fields=make('div');fields.className='fields'
    for(const [key,label,english] of [[prefix+'_FAILURE_LIMIT','错误次数','Failure limit'],[prefix+'_WINDOW_SECONDS','统计周期（秒）','Window (seconds)'],[prefix+'_'+action+'_SECONDS','暂停时长（秒）','Cooldown (seconds)']]){
      const input=field(fields,key,tr(label,english));input.type='number';input.min='1'
    }
    $('guard').append(fields)
  }
  $('guard').append(make('p',tr('只统计实际登录失败；不主动断开已登录会话。全局暂停可影响正常用户，默认关闭，请保留主机恢复权限。','Counts failed login submissions. Existing sessions are not proactively disconnected. Global pause is opt-in; retain host recovery access.')))
  $('whitelist').replaceChildren();
  const status=snapshot.ipStatus
  $('whitelist').append(make('p',tr('可信来源：','Trusted source: ')+status.source+' · '+(status.currentIp||tr('无法可靠识别 IP','IP unavailable'))))
  checkbox($('whitelist'),tr('启用登录 IP 白名单（仍需密码）','Enable login IP allowlist (password still required)'),effective('ENABLE_IP_WHITELIST')==='1',on=>{mark('ENABLE_IP_WHITELIST',on?'1':'0')})
  field($('whitelist'),'IP_WHITELIST',tr('IP 或 CIDR，逗号分隔','IPs or CIDRs, comma separated'),'192.0.2.1,2001:db8::/64')
  $('whitelist').append(make('p',tr('匹配地址跳过验证码和二次验证，不匹配仍按原策略登录。必须由主机配置可信 IP 来源，禁止信任任意转发头。已签发会话不会因修改白名单而被撤销。','Matching addresses skip CAPTCHA and MFA, not the password. Other addresses use the normal policy. Configure trusted IP source on the host; never trust arbitrary forwarded headers. Existing sessions are not revoked.')))
  $('providers').replaceChildren();$('providerDetails').replaceChildren();$('mfa').replaceChildren();$('auth').replaceChildren()
  for(const [id,en,cn] of providers)checkbox($('providers'),tr(cn,en),selected.has(id),on=>{if(on)selected.add(id);else selected.delete(id);mark('CAPTCHA_TYPE',[...selected].join(',')||'none');render()})
  if(selected.has('slider')){
    const warning=make('p',tr('旧版滑块仅作兼容用途，安全强度较低，不建议单独用于公网登录。建议使用天爱或商业验证码。','Legacy slider is for compatibility only and provides weak bot resistance. Prefer Tianai or a commercial provider for public deployments.'))
    warning.setAttribute('role','status')
    $('providerDetails').append(warning)
  }
  for(const [id,en,cn] of providers){
    if(!providerFields[id]&&id!=='tianai')continue
    const fields=make('div');fields.className='fields'
    for(const [key,e,c,hint,secret] of providerFields[id]||[])field(fields,key,tr(c,e),hint,secret)
    if(id==='tencent')field(fields,'TENCENT_REGION',tr('服务区域','Region'),'',false,[['cn',tr('中国站','China')],['intl',tr('国际站','International')]])
    if(id==='tianai'){
      fields.append(make('p',snapshot.tianaiMode==='managed'?tr('内置天爱服务，自动启动，无需额外部署。','Built-in Tianai starts automatically; no separate deployment.'):tr('使用主机配置的外部天爱服务。','Using the host-configured external Tianai service.')))
      const typeGroup=make('fieldset')
      typeGroup.className='tianai-types'
      typeGroup.append(make('legend',tr('天爱验证码类型','Tianai challenge types')))
      const types=[['SLIDER','滑块拼图','Slider puzzle'],['ROTATE','旋转验证','Rotation'],['CONCAT','滑动还原','Reconstruction'],['WORD_IMAGE_CLICK','文字点选','Word click'],['POW','工作量证明','Proof of work']]
      const chosen=new Set(effective('TIANAI_TYPE').split(',').filter(Boolean))
      const warning=make('p')
      warning.setAttribute('role','status')
      const updateWarning=()=>{warning.textContent=chosen.size?'':tr('至少选择一种天爱验证码','Choose at least one Tianai challenge type')}
      for(const [id,cn,en] of types)checkbox(typeGroup,tr(cn,en),chosen.has(id),on=>{
        if(on)chosen.add(id);else chosen.delete(id)
        mark('TIANAI_TYPE',types.map(t=>t[0]).filter(type=>chosen.has(type)).join(','))
        updateWarning()
      })
      typeGroup.append(warning)
      updateWarning()
      fields.append(typeGroup)
      field(fields,'TIANAI_MODE',tr('类型组合','Type mode'),'',false,[['random',tr('随机一种','Random one')],['all',tr('全部通过','Require all')]])
    }
    if(providerFields[id]){
      const progress=providerFields[id].filter(([key])=>key!=='RECAPTCHA_MIN_SCORE')
      fields.append(make('p',tr('已配置字段：','Configured fields: ')+progress.filter(([key])=>Object.hasOwn(patch,key)?!!patch[key]:!!snapshot.credentialStatus?.[key]?.configured).length+'/'+progress.length))
      if(providerFields[id].some(([key,,,,secret])=>secret&&snapshot.credentialStatus?.[key]?.source==='saved')){
        button(fields,tr('查看已保存厂商密钥','Reveal saved provider credentials'),()=>run(async()=>{
          const result=await post('reveal-provider',{revision:snapshot.revision,password,provider:id})
          const pre=make('pre',Object.entries(result.credentials).map(([k,v])=>k+': '+v).join('\n'))
          fields.append(pre);setTimeout(()=>pre.remove(),30000)
        }))
      }
    }
    group($('providerDetails'),tr(cn,en),fields,selected.has(id))
  }
  checkbox($('mfa'),tr('启用邮箱验证','Enable email verification'),effective('ENABLE_EMAIL_2FA')==='1',on=>{mark('ENABLE_EMAIL_2FA',on?'1':'0');render()})
  const mail=make('div');mail.className='fields';for(const [key,en,cn,hint,secret] of emailFields)field(mail,key,tr(cn,en),hint,secret)
  group($('mfa'),tr('SMTP 与收件邮箱','SMTP and recipient'),mail,effective('ENABLE_EMAIL_2FA')==='1')
  checkbox($('mfa'),tr('启用 TOTP 身份验证器','Enable TOTP authenticator'),effective('ENABLE_TOTP')==='1',on=>{mark('ENABLE_TOTP',on?'1':'0');render()})
  const totp=make('div');totp.className='fields'
  field(totp,'TOTP_SECRET',tr('Base32 密钥','Base32 secret'),'',true)
  button(totp,tr('生成新密钥','Generate new secret'),async()=>{await run(async()=>{const r=await post('seed',{password});mark('TOTP_SECRET',r.secret);enrollmentQr=r.qr;render();message(tr('新密钥已填入，请复制到身份验证器并输入动态码。','New secret filled in. Copy it into your authenticator and enter its code.'))})})
  if(enrollmentQr){const image=make('img');image.src=enrollmentQr;image.alt=tr('身份验证器绑定二维码','Authenticator enrollment QR code');image.width=180;image.height=180;totp.append(image)}
  const reveal=button(totp,tr('显示本次输入的密钥','Show newly entered secret'),()=>{const input=totp.querySelector('[name=TOTP_SECRET]');input.type=input.type==='password'?'text':'password'})
  reveal.disabled=!patch.TOTP_SECRET
  group($('mfa'),tr('身份验证器配置','Authenticator configuration'),totp,effective('ENABLE_TOTP')==='1'||!!enrollmentQr)
  field($('mfa'),'MFA_MODE',tr('二次验证模式','MFA mode'),'',false,[['all',tr('全部通过','Require both')],['any',tr('任意一种','Either method')]])
  proofField($('auth'),'password',tr('当前 Electerm 登录密码','Current Electerm password'),password,v=>password=v,true)
  proofField($('auth'),'totpCode',tr('TOTP 动态码（新绑定或生成恢复码时）','TOTP code (enrollment or recovery codes)'),totpCode,v=>totpCode=v)
  button($('auth'),tr('测试 SMTP 发送','Test SMTP delivery'),()=>run(async()=>{
    const mailPatch=Object.fromEntries(Object.entries(patch).filter(([k])=>emailFields.some(f=>f[0]===k)))
    await post('smtp-test',{revision:snapshot.revision,password,patch:mailPatch})
    message(tr('SMTP 测试邮件已发送','SMTP test message sent'))
  }))
  proofField($('auth'),'emailCode',tr('邮箱绑定验证码','Email enrollment code'),emailCode,v=>emailCode=v)
  button($('auth'),tr('发送邮箱绑定验证码','Send email enrollment code'),()=>run(async()=>{const r=await post('email',body());emailId=r.id;message(tr('已发送绑定验证码，有效期五分钟。','Enrollment code sent, valid for five minutes.'))}))
  $('restore').disabled=!snapshot.hasPrevious
  $('recovery').disabled=snapshot.restartRequired||snapshot.settings.ENABLE_TOTP!=='1'
  if(restore)message(tr('已选择恢复上一版；请检查配置并完成所需验证后保存。','Previous revision selected; check configuration and complete required confirmation before saving.'))
}
function body () {return {revision:snapshot.revision,patch,restore,password,totpCode,emailId,emailCode}}
const errors={
 'incorrect-password':['当前登录密码错误','Incorrect current password'],
 'email-confirmation-required':['需要正确的邮箱绑定验证码','A valid email enrollment code is required'],
 'totp-confirmation-required':['需要正确的 TOTP 动态码','A valid TOTP code is required'],
 'revision-conflict':['配置已被其他窗口修改，请刷新页面','Configuration changed elsewhere; reload'],
 'invalid-configuration':['配置无效，请检查字段','Invalid configuration; check fields'],
 'invalid-or-unavailable-configuration':['配置无效或服务不可用','Configuration invalid or unavailable'],
 'email-unavailable':['邮件发送失败，请检查 SMTP','Email delivery failed; check SMTP'],
 'email-rate-limited':['发送过于频繁，请稍后重试','Email rate limited'],
 'reauth-rate-limited':['验证过于频繁，请稍后重试','Too many verification attempts'],
 'restart-required':['运行策略与保存策略不一致','Running policy does not match saved policy']
}
async function post (path,data) {
  const r=await fetch('api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify(data)})
  const result=await r.json().catch(()=>({}))
  if(!r.ok){const info=errors[result.error];throw new Error(info?tr(...info):tr('操作失败','Request failed')+' ('+r.status+')')}
  return result
}
async function run (fn) {if(busy)return;busy=true;document.body.setAttribute('aria-busy','true');try{await fn()}catch(e){message(e.message,true)}finally{busy=false;document.body.removeAttribute('aria-busy')}}
function reset (value) {enrollmentQr='';closeTest();snapshot=value;patch={};restore=false;selected=new Set(value.settings.CAPTCHA_TYPE.split(',').filter(x=>x&&x!=='none'));password='';totpCode='';clearProofs();render()}
$('settings').addEventListener('submit',e=>e.preventDefault())
$('language').addEventListener('click',()=>{zh=!zh;if(snapshot)render()})
$('audit').addEventListener('click',()=>run(async()=>{
  const r=await fetch('api/audit',{cache:'no-store'})
  if(!r.ok)throw new Error(tr('无法读取审计','Audit unavailable'))
  const {entries}=await r.json()
  $('auditEntries').replaceChildren()
  const table=make('table');const head=make('tr')
  for(const label of [tr('时间','Time'),tr('事件','Event'),tr('版本','Revision')])head.append(make('th',label))
  table.append(head)
  for(const entry of entries){const row=make('tr');for(const value of [new Date(entry.at).toLocaleString(),entry.event,String(entry.revision)])row.append(make('td',value));table.append(row)}
  $('auditEntries').append(table)
}))
$('testCancel').addEventListener('click',()=>{closeTest();message(tr('测试已结束','Test ended'))})
$('testStart').addEventListener('click',()=>run(async()=>{
  if(Object.keys(patch).length||restore)throw new Error(tr('请先保存配置','Save configuration first'))
  closeTest()
  const challenge=await post('test/start',{revision:snapshot.revision,provider:$('testProvider').value})
  const parts=challenge.type==='multiple'?challenge.challenges:[challenge]
  const localTypes=['image','slider','altcha','tianai']
  const local=parts.every(part=>localTypes.includes(part.type))
  const frame=make('iframe');frame.title=tr('验证码测试','CAPTCHA test')
  // Only the trusted, strictly local renderer may use the same origin.
  // Vendor scripts always execute in an opaque sandbox.
  frame.setAttribute('sandbox',local?'allow-scripts allow-same-origin':'allow-scripts')
  testOrigin=local?location.origin:'null'
  frame.className='captcha-test-frame'
  testFrame=frame;testNonce=Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16)).join('-');testRevision=snapshot.revision
  frame.src=new URL('../api/login/captcha-test/'+(local?'local.html':'test-frame.html'),location.href).href
  frame.addEventListener('load',()=>{if(testFrame===frame)frame.contentWindow.postMessage({kind:'captcha-test-init',nonce:testNonce,challenge,lang:zh?'zh':'en'},'*')},{once:true})
  $('testFrame').replaceChildren(frame);$('testCancel').disabled=false
}))
window.addEventListener('message',async e=>{
  const m=e.data,frame=testFrame
  if(!frame||e.source!==frame.contentWindow||e.origin!==testOrigin||m?.kind!=='captcha-test-request'||m.nonce!==testNonce||!Number.isSafeInteger(m.id)||testPending)return
  const b=m.body
  if(!b||typeof b!=='object')return
  const action=b.action==='verify'?'verify':b.action==='finish'?'finish':b.retryPart!==undefined?'retry':null
  if(!action)return
  const data={action,revision:testRevision,captchaId:b.captchaId,...(action==='verify'?{part:b.part,partId:b.partId,proof:b.proof,waiting:b.waiting}:action==='retry'?{retryPart:b.retryPart}:{captchaReceipt:b.captchaReceipt})}
  const nonce=testNonce
  testPending=true
  let result={status:503,data:{}}
  try{
    const r=await fetch('api/test/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),cache:'no-store'})
    result={status:r.status,data:await r.json().catch(()=>({})),headers:{'Retry-After':r.headers.get('Retry-After')||''}}
  }catch{}finally{testPending=false}
  if(testFrame===frame&&nonce===testNonce)frame.contentWindow.postMessage({kind:'captcha-test-response',nonce,id:m.id,...result},'*')
})
$('check').addEventListener('click',()=>run(async()=>{const r=await post('check',body());message(tr('配置格式检查通过。','Configuration validation passed. ')+(r.emailConfirmation?tr('需要邮箱绑定确认。','Email confirmation required. '):'')+(r.totpConfirmation?tr('需要 TOTP 动态码。','TOTP confirmation required. '):'')+tr('不代表厂商线上验证已通过。','This is not a live vendor verification.'))}))
$('save').addEventListener('click',()=>run(async()=>{if(!confirm(tr('保存并立即应用于新登录？','Save and apply immediately to new logins?')))return;reset(await post('save',body()));message(tr('配置已加密保存并立即生效。','Encrypted configuration saved and active.'))}))
$('restore').addEventListener('click',()=>{if(!snapshot||!snapshot.hasPrevious)return;restore=true;patch={};clearProofs();render()})
$('recovery').addEventListener('click',()=>run(async()=>{if(!confirm(tr('旧恢复码将立即失效，继续？','Replace all previous recovery codes?')))return;const r=await post('recovery',{revision:snapshot.revision,password,totpCode});$('codes').textContent=r.codes.join('\n');$('codes').hidden=false;password='';totpCode='';$('password').value='';$('totpCode').value='';snapshot.recoveryCount=r.codes.length;message(tr('请离线保存恢复码，仅显示这一次。','Store these codes offline; they are shown only once.'))}))
try{const r=await fetch('api',{cache:'no-store'});if(!r.ok)throw new Error('HTTP '+r.status);reset(await r.json())}catch(e){$('settings').hidden=true;message(tr('无法读取配置，请先登录 Electerm Web。','Cannot load settings. Sign in to Electerm Web first.')+' '+e.message,true)}
