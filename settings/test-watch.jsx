// The console's side of a commercial CAPTCHA test: a link that opens the
// test window (settings/test-window.jsx) and what the server knows about the
// test meanwhile. The two pages never talk to each other.
import React, { useEffect, useState } from 'react'
import { Alert, Button } from 'antd'
import TestStages from './test-stages.jsx'

export default function TestWatch({ provider, lang, call }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  const [opened, setOpened] = useState(0)
  const [result, setResult] = useState(null)
  useEffect(() => {
    if (!opened) return undefined
    let alive = true, timer
    const poll = async () => {
      try {
        const response = await call('api/test/status')
        const status = response.ok ? await response.json() : null
        // Not the result of a test before this one.
        if (alive && status && status.startedAt >= opened - 60_000) setResult(status)
      } catch { /* The next poll tries again. */ }
      if (alive) timer = setTimeout(poll, 2000)
    }
    poll()
    return () => {
      alive = false
      clearTimeout(timer)
    }
  }, [opened])
  return (
    <>
      <Alert type="info" showIcon message={t('Complete the CAPTCHA in the test window. The result appears here too.', '请在测试窗口中完成验证码，结果会同步显示在这里。')} />
      <Button type="primary" href={'test-window.html#provider=' + encodeURIComponent(provider)} target="_blank" rel="noopener noreferrer" onClick={() => setOpened(Date.now())}>{opened ? t('Open the test window again', '重新打开测试窗口') : t('Open the test window', '打开测试窗口')}</Button>
      <TestStages result={result} lang={lang} />
    </>
  )
}
