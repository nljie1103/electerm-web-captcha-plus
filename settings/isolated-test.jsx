import React, { useEffect, useRef, useState } from 'react'
import { Alert } from 'antd'
import { testAction } from './test-bridge.js'

export default function IsolatedTest({ challenge, lang }) {
  const frame = useRef(null)
  const [verified, setVerified] = useState(false)
  const [height, setHeight] = useState(420)
  const nonce = useRef(Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join(''))
  // The nonce goes to the first document loaded in this frame only. A later
  // load is a navigation away from the test page and receives nothing.
  const initialized = useRef(false)
  useEffect(() => {
    let disposed = false, busy = false, count = 0
    const receive = async (event) => {
      const message = event.data
      if (event.source !== frame.current?.contentWindow || event.origin !== 'null' || message?.nonce !== nonce.current) return
      if (message.kind === 'resize') {
        if (Number.isFinite(message.height))setHeight(Math.max(420, Math.min(900, message.height + 20)))
        return
      }
      if (message.kind !== 'request' || typeof message.id !== 'number') return
      const reply = (status, data, retryAfter = null) => {
        if (!disposed)frame.current?.contentWindow?.postMessage({ kind: 'response', nonce: nonce.current, id: message.id, status, data, retryAfter }, '*')
      }
      // Answer every well-formed request so the frame never waits for its timeout.
      if (verified || count >= 100) return reply(410, { error: 'test-expired' })
      if (busy) return reply(429, { error: 'test-busy' }, '1')
      const body = testAction(message.body, challenge)
      if (!body) return reply(400, { error: 'invalid-test-request' })
      busy = true
      count++
      try {
        const response = await fetch('api/test/action', { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
        const data = await response.json()
        if (body.action === 'finish' && response.ok && data.verified === true && data.revision === challenge.revision) {
          if (!disposed)setVerified(true)
          return
        }
        reply(response.status, data, response.headers.get('Retry-After'))
      } catch { reply(503, { error: 'test-provider-unavailable' }) } finally {
        busy = false
      }
    }
    window.addEventListener('message', receive)
    return () => {
      disposed = true
      window.removeEventListener('message', receive)
    }
  }, [challenge, verified])
  if (verified) return <Alert showIcon type="success" message={(lang === 'zh' ? '服务端验证通过，配置版本 ' : 'Server verification passed, configuration revision ') + challenge.revision} />
  return (
    <iframe
      ref={frame}
      title={lang === 'zh' ? '隔离商业验证码测试' : 'Isolated commercial CAPTCHA test'}
      sandbox="allow-scripts allow-forms"
      referrerPolicy="no-referrer"
      src="isolated-test.html"
      style={{ width: '100%', height, border: 0 }}
      onLoad={() => {
        if (initialized.current) return
        initialized.current = true
        frame.current?.contentWindow?.postMessage({ kind: 'init', nonce: nonce.current, challenge, lang, mode: document.documentElement.dataset.theme || 'light', origin: location.origin }, '*')
      }}
    />
  )
}
