"""Reuse Plus security settings UI with the official extension's authenticated API."""
from pathlib import Path
import sys
import subprocess
assert subprocess.check_output(['git','-C',sys.argv[1],'rev-parse','HEAD'],text=True).strip()=='930784dc6acb281f4ee96b15b2d2797bff94d0c9', 'Use the pinned Plus commit or explicitly update the baseline.'
s=subprocess.check_output(['git','-C',sys.argv[1],'show','HEAD:src/client/simple-auth/plus-security-settings.jsx'],text=True)
s="import React from 'react'\n"+s
s=s.replace("import './plus-security-settings.styl'","import NativeTestFrame from './native-test-frame.jsx'")
s=s.replace("import CaptchaGroup, { captchaComplete, captchaPayload } from './captcha-group.jsx'","")
s=s.replace("from './turnstile-errors.js'","from '../ui/turnstile-errors.js'").replace("from './security-form-fields.js'","from '../ui/security-form-fields.js'")
s=s.replace("export default function SecuritySettings ()","export default function SecuritySettings ({lang})")
s=s.replace("  const [data, setData] = useState(null)","  const [data, setData] = useState(null)\n  const [password,setPassword]=useState('')\n  const [recoveryProof,setRecoveryProof]=useState('')")
s=s.replace("const zh = /^zh/i.test(String(window.store?.config?.language || navigator.language))","const zh = lang === 'zh'")
s=s.replace("  const url = window.et.url('/api/plus/security-settings')","  const url = 'api'")
a=s.index('  const request = ');b=s.index('  const load = ',a)
s=s[:a]+"""  // Adapt the exact Plus UI contract to existing protected extension endpoints.
  const request = (path, method = 'GET', body) => {
    const route=path.slice(url.length)
    if(method==='GET')return fetch(path,{credentials:'same-origin',cache:'no-store'})
    let payload={...body}
    if(route==='/captcha-test/challenge'){
      path=url+'/test/start';payload.provider=payload.provider||''
    }else{
      payload.password=password
      if(method==='PUT'||route==='/restore'){
        path=url+'/save'
        payload={...payload,restore:route==='/restore',totpCode:body.totpProof,emailId:body.emailEnrollmentId,emailCode:body.emailProof}
      }else if(route==='/email-enrollment')path=url+'/email'
      else if(route==='/recovery-codes'){path=url+'/recovery';payload.totpCode=recoveryProof}
    }
    return fetch(path,{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})
  }
"""+s[b:]
s=s.replace("setData(await response.json())","const snap=await response.json()\n    setData({...snap,policy:snap.settings,ipWhitelist:snap.ipStatus,tianaiService:snap.tianaiService})")
# Preserve existing extension reauthentication instead of weakening it.
s=s.replace("const canSave = !!data && dirty && !busy","const canSave = !!data && dirty && !busy && !!password")
s=s.replace("setMessage(null)\n    try","setMessage(null)\n    try")
s=s.replace("    clearDraft()\n    await load()","    clearDraft()\n    setPassword('');setRecoveryProof('')\n    await load()")
s=s.replace("A valid administrator session is sufficient for settings and tests. New email and authenticator bindings still require proof. Keep host recovery access.","The extension preserves reauthentication for sensitive changes. New email and authenticator bindings require proof. Keep host recovery access.").replace("有效管理员会话内可直接保存及测试，无须重复登录验证。首次绑定或更换邮箱和身份验证器仍须验证。请保留主机恢复权限。","独立扩展的敏感操作仍须重新验证当前密码。首次绑定或更换邮箱和身份验证器仍须验证。请保留主机恢复权限。")
s=s.replace("Applies to administrators and members.","Applies to the administrator login of this host.").replace("管理员与普通用户共用白名单。","适用于当前宿主管理员登录。").replace("Shared by administrators and members. Counts actual failed login submissions, including password or MFA errors.","Counts failed login submissions that reach the extension, including password or MFA errors.").replace("管理员与普通用户共用，统计实际失败的登录提交（密码、验证码或二次验证错误）；","统计到达扩展的实际失败登录提交（密码、验证码或二次验证错误）；")
s=s.replace("        {data && (\n            <>","        {data && (\n            <>",1)
marker="          {data && (\n            <>"
assert marker in s
s=s.replace(marker,marker+"""
              <section className='plus-security-section'>
                <div className='plus-security-heading'><h3>{t('Confirm administrator credentials','确认管理员凭据')}</h3></div>
                <Input.Password aria-label={t('Current Electerm password','当前 Electerm 登录密码')} autoComplete='current-password' value={password} onChange={e=>setPassword(e.target.value)} disabled={busy} />
                <p className='plus-security-muted'>{t('Required for saving, SMTP tests, revealing saved secrets and recovery code replacement.','保存配置、SMTP 测试、显示已保存密钥及替换恢复码时需要当前密码。')}</p>
              </section>
""",1)
a=s.index('  const verifyCaptchaTest = ');b=s.index('  const testMail = ',a);s=s[:a]+s[b:]
a=s.index('                    <CaptchaGroup test ');b=s.index('                  </div>',a)
s=s[:a]+"""                    <NativeTestFrame key={captchaTest.id} challenge={captchaTest} revision={captchaTest.revision} lang={zh?'zh':'en'} />
                    <Button disabled={busy} onClick={clearCaptchaTest}>{t('Cancel test', '取消测试')}</Button>
"""+s[b:]
s=s.replace("disabled={busy || dirty} onClick={() => revealed", "disabled={busy || dirty || !password} onClick={() => revealed")
s=s.replace("disabled={busy || dirty} onClick={testMail}","disabled={busy || dirty || !password} onClick={testMail}")
s=s.replace("disabled={busy} onClick={sendBindingCode}","disabled={busy || !password} onClick={sendBindingCode}")
s=s.replace("disabled={busy || !data.hasPrevious}","disabled={busy || !data.hasPrevious || !password}")
s=s.replace("                <Button disabled={busy || data.restartRequired || data.policy.ENABLE_TOTP !== '1' || dirty} onClick={generateRecovery}","                {data.policy.ENABLE_TOTP === '1' && <Input aria-label={t('Current authenticator code','当前身份验证器动态码')} value={recoveryProof} inputMode='numeric' maxLength={6} onChange={e=>setRecoveryProof(e.target.value)} />}\n                <Button disabled={busy || data.restartRequired || data.policy.ENABLE_TOTP !== '1' || dirty || !password || !validTotpProof(recoveryProof)} onClick={generateRecovery}")
# Preserve the existing saved-revision restore rules. Binding proof errors are surfaced.
s=s.replace("detail?.error === 'email-proof-required'","['email-proof-required','email-confirmation-required'].includes(detail?.error)")
s=s.replace("setMessage({ type: 'error', text: t('SMTP test failed. Check settings, revision and send rate.', 'SMTP 测试失败，请检查配置、版本及发送频率。') })","const detail=await response.json().catch(()=>({}))\n      setMessage({ type: 'error', text: t('SMTP test failed: ', 'SMTP 测试失败：')+(detail.error||response.status) })")
# The official host's existing restore API requires new binding proof when a
# previous revision would activate a different mail/TOTP identity.
s=s.replace("  const [recoveryProof,setRecoveryProof]=useState('')","  const [recoveryProof,setRecoveryProof]=useState('')\n  const [restoreRequirements,setRestoreRequirements]=useState(null)")
s=s.replace("const clearDraft = () => {","const clearDraft = () => { setRestoreRequirements(null);")
s=s.replace("    if (!restore && !canSave) return","""    if (!restore && !canSave) return
    if (restore && !restoreRequirements) {
      const check = await request(url + '/check','POST',{revision:data.revision,restore:true})
      if (!check.ok) {
        setMessage({type:'error',text:t('Cannot check previous settings. Verify your current password and revision.','无法检查历史配置，请核对当前密码和配置版本。')})
        return
      }
      const requirements = await check.json()
      if (requirements.emailConfirmation || requirements.totpConfirmation) {
        clearDraft()
        setRestoreRequirements(requirements)
        return
      }
    }""")
s=s.replace("? { revision: data.revision }\n      : {","? { revision: data.revision,totpProof,emailEnrollmentId:emailEnrollment?.id,emailProof }\n      : {")
s=s.replace("{ revision: data.revision, patch: mailPatch }","{ revision: data.revision, patch: mailPatch,...(restoreRequirements?{restore:true}:{}) }")
s=s.replace("                {auditEntries && <div", """                {restoreRequirements && <div className='plus-security-subsection'>
                  <Alert type='info' showIcon message={t('Verify the previous credentials before restoring','恢复历史配置前请验证原绑定')} />
                  {restoreRequirements.emailConfirmation && <>
                    <Button disabled={busy||!password} onClick={sendBindingCode}>{t('Send binding code','发送绑定验证码')}</Button>
                    {emailEnrollment && <Input aria-label={t('Restore email binding code','恢复邮箱绑定验证码')} value={emailProof} inputMode='numeric' maxLength={6} onChange={e=>setEmailProof(e.target.value.replace(/[^0-9]/g,''))}/>}
                  </>}
                  {restoreRequirements.totpConfirmation && <Input aria-label={t('Restore authenticator code','恢复身份验证器验证码')} value={totpProof} inputMode='numeric' maxLength={6} onChange={e=>setTotpProof(e.target.value.replace(/[^0-9]/g,''))}/>}
                  <Space wrap>
                    <Button type='primary' disabled={busy||!password||(restoreRequirements.emailConfirmation&&!emailReady)||(restoreRequirements.totpConfirmation&&!validTotpProof(totpProof))} onClick={()=>write(true)}>{t('Confirm restore','确认恢复')}</Button>
                    <Button disabled={busy} onClick={clearDraft}>{t('Cancel restore','取消恢复')}</Button>
                  </Space>
                </div>}
                {auditEntries && <div""")
s=s.replace("const canSave = !!data && dirty && !busy && !!password","const canSave = !!data && dirty && !busy && !!password && !restoreRequirements")
s=s.replace("disabled={busy || !data.hasPrevious || !password}","disabled={busy || !data.hasPrevious || !password || !!restoreRequirements}")
# Present truthful SMTP results even if the saved operation's audit write fails.
s=s.replace("const detail = response.status === 400 ? await response.json().catch(() => null) : null","const detail = await response.json().catch(() => null)")
s=s.replace(": messages[response.status] || t('Save failed.', '保存失败。')",": detail?.error === 'totp-confirmation-required' ? t('Authenticator confirmation required. Check the six-digit code.','需要验证身份验证器，请检查六位动态码。') : messages[response.status] || t('Save failed.', '保存失败。')")
# Old slider remains for compatibility, explicitly labelled as weaker.
s=s.replace("                {selectedProviders.includes('tianai') && data.tianaiService?.available", "                {selectedProviders.includes('slider') && <Alert type='warning' showIcon message={t('Legacy slider is for compatibility only; prefer Tianai or a commercial CAPTCHA.','旧滑块仅用于兼容，建议优先使用天爱或商业验证码。')} />}\n                {selectedProviders.includes('tianai') && data.tianaiService?.available")
Path('settings/native-security.jsx').write_text('// Generated from Plus plus-security-settings.jsx.\n'+s)
