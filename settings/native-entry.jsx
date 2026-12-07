import React,{useState} from 'react'
import {createRoot} from 'react-dom/client'
import {ConfigProvider,Button,Input,Space,theme} from 'antd'
import SecuritySettings from './native-security.jsx'
import {setHost} from '../ui/host.js'
const base = location.pathname.replace(/\/captcha-settings\/.*$/, '')
setHost({React,Button,Input,url:path=>base+path})
function App(){
  const [lang,setLang]=useState(/^zh/i.test(navigator.language)?'zh':'en')
  const [dark,setDark]=useState(matchMedia('(prefers-color-scheme: dark)').matches)
  document.documentElement.dataset.theme=dark?'dark':'light'
  return <ConfigProvider theme={{algorithm:dark?theme.darkAlgorithm:theme.defaultAlgorithm,token:{borderRadius:3,motion:false}}}>
    <header className='extension-header'><strong>Electerm Web CAPTCHA Plus</strong><Space><Button onClick={()=>setLang(lang==='zh'?'en':'zh')}>{lang==='zh'?'English':'中文'}</Button><Button onClick={()=>setDark(v=>!v)}>{dark?'☀':'☾'}</Button></Space></header>
    <SecuritySettings lang={lang}/>
  </ConfigProvider>
}
createRoot(document.getElementById('root')).render(<App/>)
