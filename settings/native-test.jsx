// One CAPTCHA test: the same widgets, states and requests as on the login
// page, against the test engine (settings/routes/tests.js). It finishes by
// itself once the server has verified every part. It cannot produce a
// sign-in: the receipt belongs to the test engine and is used up here.
import React, { useEffect, useRef, useState } from 'react'
import { Alert } from 'antd'
import CaptchaGroup from '../ui/captcha-group.jsx'
import useCaptchaVerification from '../ui/use-captcha-verification.js'
import { captchaErrorText } from '../ui/captcha-errors.js'
import TestStages from './test-stages.jsx'

export default function NativeTest({ challenge, lang, call, onFinished }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  const [answers, setAnswers] = useState({})
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [done, setDone] = useState(false)
  const alive = useRef(true)
  const finishing = useRef(false)
  const reported = useRef({})
  const reports = useRef(Promise.resolve())
  const send = body => call('api/test/action', { method: 'POST', body: { ...body, revision: challenge.revision, requestId: challenge.requestId } })
  // postJson's transport: the login page's requests under the test's names.
  const request = (_url, options) => {
    const body = JSON.parse(options.body)
    return call('api/test/action', { ...options, body: { ...body, revision: challenge.revision, requestId: challenge.requestId, action: body.action || 'retry' } })
  }
  const lost = () => setError(t('Test expired or settings changed. Start again.', '测试已过期或配置已更改，请重新开始。'))
  const progress = useCaptchaVerification(challenge, answers, setAnswers, lost, () => '', request)

  // The stages, from the server.
  useEffect(() => {
    alive.current = true
    let timer
    const poll = async () => {
      try {
        const response = await call('api/test/status?requestId=' + challenge.requestId)
        if (alive.current && response.ok) setResult(await response.json())
      } catch { /* The next poll or the test itself reports it. */ }
      if (alive.current) timer = setTimeout(poll, 2000)
    }
    poll()
    return () => {
      alive.current = false
      clearTimeout(timer)
    }
  }, [])

  // The widget itself is the browser's to report; it proves nothing more.
  // Whether a failure belongs to showing the widget or to the challenge in it
  // is for the server to tell, which knows what came before.
  useEffect(() => {
    for (const part of Object.values(progress.parts || {})) {
      const state = part.phase === 'ready' ? 'ready' : ['failed', 'unavailable'].includes(part.phase) ? 'failed' : part.phase === 'initializing' && part.sdk ? 'loaded' : null
      if (!state || reported.current[part.key] === part.id + ':' + state) continue
      reported.current[part.key] = part.id + ':' + state
      const body = { action: 'report', part: part.key, state, ...(state === 'ready' && part.closed ? { closed: true } : {}), ...(state === 'failed' && part.error ? { code: part.error } : {}) }
      // One after another: the last thing that happened is the one that counts.
      reports.current = reports.current.then(() => send(body)).catch(() => {})
    }
  }, [progress])

  useEffect(() => {
    if (!progress.receipt || finishing.current) return
    finishing.current = true
    const finish = async () => {
      try {
        const response = await send({ action: 'finish', captchaId: challenge.id, captchaReceipt: progress.receipt })
        const answer = await response.json()
        if (!response.ok || answer.verified !== true || answer.revision !== challenge.revision) throw new Error('Test expired')
        const status = await call('api/test/status?requestId=' + challenge.requestId)
        if (!alive.current) return
        if (status.ok) setResult(await status.json())
        setDone(true)
        onFinished?.()
      } catch {
        finishing.current = false
        if (alive.current) lost()
      }
    }
    finish()
  }, [progress.receipt])

  return (
    <div className="console-test">
      {!done && <CaptchaGroup challenge={challenge} answers={answers} setAnswers={setAnswers} lang={lang} labels={{}} mode={document.documentElement.dataset.theme || 'light'} test progress={progress} />}
      {error && !done && <Alert showIcon type="error" message={captchaErrorText(error, lang) || error} />}
      <TestStages result={result} lang={lang} />
    </div>
  )
}
