import React, { useState, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { ConfigProvider, Button, Input, theme } from 'antd'
import SecuritySettings from './native-security.jsx'
import { Glyph } from './console-ui.jsx'
import { setHost } from '../ui/host.js'
const base = location.pathname.replace(/\/captcha-settings\/.*$/, '')
setHost({ React, Button, Input, url: path => base + path })
function preference(key, fallback, allowed) {
  try {
    const value = localStorage.getItem('captcha-plus.ui.' + key)
    return allowed.includes(value) ? value : fallback
  } catch { return fallback }
}
function App() {
  const [lang, setLang] = useState(() => preference('language', /^zh/i.test(navigator.language) ? 'zh' : 'en', ['zh', 'en']))
  const [mode, setMode] = useState(() => preference('theme', matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light', ['dark', 'light']))
  const dark = mode === 'dark', zh = lang === 'zh'
  useEffect(() => {
    document.documentElement.dataset.theme = mode
    document.documentElement.lang = lang
    try {
      localStorage.setItem('captcha-plus.ui.language', lang)
      localStorage.setItem('captcha-plus.ui.theme', mode)
    } catch { /* Storage unavailable (private mode): preferences last for this page only. */ }
  }, [lang, mode])
  return (
    <ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm, token: { colorPrimary: dark ? '#7c9cf5' : '#315fc9', borderRadius: 9, controlHeight: 38, fontSize: 14, motion: false, fontFamily: 'inherit', colorBgContainer: dark ? '#1b2330' : '#ffffff', colorBorder: dark ? '#354154' : '#dce2eb' } }}>
      <header className="extension-header">
        <a className="console-brand" href={base + '/'} aria-label={zh ? '返回 Electerm' : 'Back to Electerm'}><span className="console-brand-mark"><Glyph name="captcha" size={25} /></span><span><strong>Electerm</strong><small>CAPTCHA Plus</small></span></a>
        <div className="console-header-actions">
          <a className="console-back" href={base + '/'}><Glyph name="back" size={16} /><span>{zh ? '返回终端' : 'Back to terminal'}</span></a>
          <Button aria-label={zh ? '切换英文' : 'Switch to Chinese'} onClick={() => setLang(zh ? 'en' : 'zh')}>{zh ? 'EN' : '中文'}</Button>
          <Button aria-label={zh ? (dark ? '切换浅色主题' : '切换深色主题') : (dark ? 'Switch to light theme' : 'Switch to dark theme')} icon={<Glyph name={dark ? 'sun' : 'moon'} />} onClick={() => setMode(dark ? 'light' : 'dark')} />
        </div>
      </header>
      <SecuritySettings lang={lang} />
    </ConfigProvider>
  )
}
createRoot(document.getElementById('root')).render(<App />)
