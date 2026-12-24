import React, { useState, useEffect, useRef } from 'react'
import { Alert, Button } from 'antd'
import CaptchaGroup from '../ui/captcha-group.jsx'
import useCaptchaVerification from '../ui/use-captcha-verification.js'
import { captchaErrorText, isHostnameError } from '../ui/captcha-errors.js'
import { hostnameAdminText } from './hostname-text.js'

export default function NativeTest({ challenge, lang, transport }) {
  const [answers, setAnswers] = useState({})
  const [message, setMessage] = useState('')
  const [done, setDone] = useState(false)
  const [busy, setBusy] = useState(false)
  const alive = useRef(true)
  useEffect(() => () => {
    alive.current = false
  }, [])
  const zh = lang === 'zh'
  const failure = code => setMessage(captchaErrorText(code, lang) || (zh ? '验证失败或过期，请取消后重新测试' : 'Verification failed or expired. Cancel and start again.'))
  const request = (_url, options) => {
    const body = JSON.parse(options.body)
    return (transport || fetch)('api/test/action', { ...options, credentials: 'same-origin', body: JSON.stringify({ ...body, revision: challenge.revision, requestId: challenge.requestId, action: body.action || (body.retryPart !== undefined ? 'retry' : 'finish') }) })
  }
  const progress = useCaptchaVerification(challenge, answers, setAnswers, failure, failure, () => '', request)
  async function finish() {
    if (!progress.receipt || busy || done) return
    setBusy(true)
    try {
      const response = await request('', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'finish', captchaId: challenge.id, captchaReceipt: progress.receipt }) })
      const result = await response.json()
      const latest = transport ? null : await fetch('api', { credentials: 'same-origin', cache: 'no-store' })
      if (!response.ok || result.verified !== true || result.revision !== challenge.revision || (!transport && (!latest.ok || (await latest.json()).revision !== challenge.revision))) throw new Error('Test expired')
      if (alive.current) {
        setDone(true)
        setMessage((zh ? '服务端验证通过，配置版本 ' : 'Server verification passed, configuration revision ') + result.revision)
      }
    } catch { if (alive.current)failure() } finally {
      if (alive.current)setBusy(false)
    }
  }
  return (
    <div>
      {!done && <CaptchaGroup challenge={challenge} answers={answers} setAnswers={setAnswers} lang={lang} labels={{ refreshCaptcha: zh ? '重试' : 'Retry' }} mode={document.documentElement.dataset.theme || 'light'} test progress={progress} disabled={busy} allowRefresh={false} onRefresh={failure} onError={failure} />}
      <Button disabled={!progress.receipt || busy || done} onClick={finish}>{zh ? '测试服务端验证' : 'Verify provider response'}</Button>
      {[progress.error, ...Object.values(progress.partErrors || {})].some(isHostnameError) && <Alert showIcon type="error" message={hostnameAdminText[zh ? 1 : 0]} />}
      {message && <Alert showIcon type={done ? 'success' : 'error'} message={message} />}
    </div>
  )
}
