import React from 'react'
import { createRoot } from 'react-dom/client'
import { Button, Input, ConfigProvider, theme } from 'antd'
import { setHost } from '../ui/host.js'
import NativeTest from './native-test.jsx'

let initialized = false
function initialize(event) {
  const init = event.data
  if (initialized || event.source !== parent || event.origin === 'null' || init?.kind !== 'init' || init.origin !== event.origin || !(/^[a-f0-9]{32}$/).test(init.nonce)) return
  initialized = true
  window.removeEventListener('message', initialize)
  const base = location.pathname.replace(/\/captcha-settings\/.*$/, '')
  setHost({ React, Button, Input, url: path => init.origin + base + path })
  document.documentElement.dataset.theme = init.mode
  let serial = 0
  const pending = new Map()
  window.addEventListener('message', (event) => {
    const msg = event.data
    if (event.source !== parent || event.origin !== init.origin || msg?.nonce !== init.nonce || msg.kind !== 'response') return
    const resolve = pending.get(msg.id)
    if (resolve) {
      pending.delete(msg.id)
      resolve(msg)
    }
  })
  const request = (_url, options) => new Promise((resolve) => {
    const id = ++serial
    const timeout = setTimeout(() => {
      pending.delete(id)
      resolve(new Response(null, { status: 503 }))
    }, 20000)
    pending.set(id, (msg) => {
      clearTimeout(timeout)
      resolve(new Response(JSON.stringify(msg.data), { status: msg.status, headers: msg.retryAfter ? { 'Retry-After': msg.retryAfter } : {} }))
    })
    parent.postMessage({ kind: 'request', nonce: init.nonce, id, body: JSON.parse(options.body) }, init.origin)
  })
  createRoot(document.getElementById('root')).render(<ConfigProvider theme={{ algorithm: init.mode === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm }}><NativeTest challenge={init.challenge} lang={init.lang} transport={request} /></ConfigProvider>)
  new ResizeObserver(() => parent.postMessage({ kind: 'resize', nonce: init.nonce, height: document.body.scrollHeight }, init.origin)).observe(document.body)
}
window.addEventListener('message', initialize)
