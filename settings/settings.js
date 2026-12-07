import { providers, providerFields, emailFields } from './fields.js'

const $ = id => document.getElementById(id)
let zh = !navigator.language.toLowerCase().startsWith('en')
let snapshot, patch = {}, selected = new Set(), restore = false, emailId = '', busy = false
let password = '', totpCode = '', emailCode = ''
const tr = (cn,en) => zh ? cn : en
const defaults = { TIANAI_TYPE: 'SLIDER', TIANAI_MODE:'random', MFA_MODE:'all', TENCENT_REGION:'cn' }
const effective = key => Object.hasOwn(patch,key) ? patch[key] : snapshot.settings[key] ?? defaults[key] ?? ''
const make = (tag, text) => { const el=document.createElement(tag); if(text!==undefined) el.textContent=text; return el }
function message (value, error=false) { $('notice').textContent=value; $('notice').classList.toggle('error',error) }
function clearProofs () { emailId='';emailCode='';$('codes').hidden=true; $('codes').textContent='' }
function mark (key,value) { patch[key]=value;restore=false;clearProofs() }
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
function render () {
  document.documentElement.lang=zh?'zh-CN':'en'
  for(const [id,cn,en] of [['title','登录安全设置','Login security'],['captchaTitle','验证码','CAPTCHA providers'],['mfaTitle','二次验证','Two-factor verification'],['authTitle','保存与验证','Review and save'],['recoveryTitle','恢复码','Recovery codes'],['check','检查配置','Check configuration'],['save','保存配置','Save configuration'],['restore','恢复上一版','Restore previous'],['recovery','生成恢复码','Generate recovery codes']])$(id).textContent=tr(cn,en)
  $('language').textContent=zh?'English':'中文'
  $('captchaHint').textContent=tr('可同时启用多个验证码，所有选中项必须通过。厂商密钥在服务端加密保存。','Enable one or more providers; every selected provider must pass. Secrets are encrypted on the server.')
  $('activation').textContent=snapshot.restartRequired?tr('有待生效的配置。请重启 Electerm Web 后检查登录。','Saved changes are pending. Restart Electerm Web and verify login.'):tr('保存不会立即改变正在运行的认证策略；需重启宿主生效。保留主机恢复权限。','Saving does not change the running policy. Restart the host to activate it. Keep host recovery access.')
  $('recoveryHint').textContent=tr('启用 TOTP 并重启后可生成一次性恢复码。新生成会使旧码失效。当前剩余：','After enabling TOTP and restarting, generate one-use recovery codes. New codes replace old ones. Remaining: ')+snapshot.recoveryCount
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
      fields.append(make('p',snapshot.tianaiConfigured?tr('已配置主机服务密钥','Host service token configured'):tr('需先在宿主部署天爱服务并设置 TIANAI_TOKEN','Deploy the companion and set TIANAI_TOKEN on the host first')))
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
    group($('providerDetails'),tr(cn,en),fields,selected.has(id))
  }
  checkbox($('mfa'),tr('启用邮箱验证','Enable email verification'),effective('ENABLE_EMAIL_2FA')==='1',on=>{mark('ENABLE_EMAIL_2FA',on?'1':'0');render()})
  const mail=make('div');mail.className='fields';for(const [key,en,cn,hint,secret] of emailFields)field(mail,key,tr(cn,en),hint,secret)
  group($('mfa'),tr('SMTP 与收件邮箱','SMTP and recipient'),mail,effective('ENABLE_EMAIL_2FA')==='1')
  checkbox($('mfa'),tr('启用 TOTP 身份验证器','Enable TOTP authenticator'),effective('ENABLE_TOTP')==='1',on=>{mark('ENABLE_TOTP',on?'1':'0');render()})
  const totp=make('div');totp.className='fields'
  field(totp,'TOTP_SECRET',tr('Base32 密钥','Base32 secret'),'',true)
  button(totp,tr('生成新密钥','Generate new secret'),async()=>{await run(async()=>{const r=await post('seed',{password});mark('TOTP_SECRET',r.secret);render();message(tr('新密钥已填入，请复制到身份验证器并输入动态码。','New secret filled in. Copy it into your authenticator and enter its code.'))})})
  const reveal=button(totp,tr('显示本次输入的密钥','Show newly entered secret'),()=>{const input=totp.querySelector('[name=TOTP_SECRET]');input.type=input.type==='password'?'text':'password'})
  reveal.disabled=!patch.TOTP_SECRET
  group($('mfa'),tr('身份验证器配置','Authenticator configuration'),totp,effective('ENABLE_TOTP')==='1')
  field($('mfa'),'MFA_MODE',tr('二次验证模式','MFA mode'),'',false,[['all',tr('全部通过','Require both')],['any',tr('任意一种','Either method')]])
  proofField($('auth'),'password',tr('当前 Electerm 登录密码','Current Electerm password'),password,v=>password=v,true)
  proofField($('auth'),'totpCode',tr('TOTP 动态码（新绑定或生成恢复码时）','TOTP code (enrollment or recovery codes)'),totpCode,v=>totpCode=v)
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
 'restart-required':['先重启宿主应用','Restart the host first']
}
async function post (path,data) {
  const r=await fetch('api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify(data)})
  const result=await r.json().catch(()=>({}))
  if(!r.ok){const info=errors[result.error];throw new Error(info?tr(...info):tr('操作失败','Request failed')+' ('+r.status+')')}
  return result
}
async function run (fn) {if(busy)return;busy=true;document.body.setAttribute('aria-busy','true');try{await fn()}catch(e){message(e.message,true)}finally{busy=false;document.body.removeAttribute('aria-busy')}}
function reset (value) {snapshot=value;patch={};restore=false;selected=new Set(value.settings.CAPTCHA_TYPE.split(',').filter(x=>x&&x!=='none'));password='';totpCode='';clearProofs();render()}
$('settings').addEventListener('submit',e=>e.preventDefault())
$('language').addEventListener('click',()=>{zh=!zh;if(snapshot)render()})
$('check').addEventListener('click',()=>run(async()=>{const r=await post('check',body());message(tr('配置格式检查通过。','Configuration validation passed. ')+(r.emailConfirmation?tr('需要邮箱绑定确认。','Email confirmation required. '):'')+(r.totpConfirmation?tr('需要 TOTP 动态码。','TOTP confirmation required. '):'')+tr('不代表厂商线上验证已通过。','This is not a live vendor verification.'))}))
$('save').addEventListener('click',()=>run(async()=>{if(!confirm(tr('保存配置，重启宿主后生效。继续？','Save configuration, effective after host restart?')))return;reset(await post('save',body()));message(tr('配置已加密保存，请重启 Electerm Web。','Encrypted configuration saved. Restart Electerm Web.'))}))
$('restore').addEventListener('click',()=>{if(!snapshot||!snapshot.hasPrevious)return;restore=true;patch={};clearProofs();render()})
$('recovery').addEventListener('click',()=>run(async()=>{if(!confirm(tr('旧恢复码将立即失效，继续？','Replace all previous recovery codes?')))return;const r=await post('recovery',{revision:snapshot.revision,password,totpCode});$('codes').textContent=r.codes.join('\n');$('codes').hidden=false;password='';totpCode='';$('password').value='';$('totpCode').value='';snapshot.recoveryCount=r.codes.length;message(tr('请离线保存恢复码，仅显示这一次。','Store these codes offline; they are shown only once.'))}))
try{const r=await fetch('api',{cache:'no-store'});if(!r.ok)throw new Error('HTTP '+r.status);reset(await r.json())}catch(e){$('settings').hidden=true;message(tr('无法读取配置，请先登录 Electerm Web。','Cannot load settings. Sign in to Electerm Web first.')+' '+e.message,true)}
