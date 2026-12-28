// The stages of a CAPTCHA test, as the server recorded them
// (settings/routes/tests.js). Loading a script, showing a widget or reaching
// the vendor is never shown as a successful verification: only the last two
// stages say that, and only the server sets them. A widget that is shown
// counts as working once it was completed.
import React from 'react'
import { Alert, Tag } from 'antd'
import { captchaErrorText, isHostnameError } from '../ui/captcha-errors.js'
import { providers } from '../ui/provider-names.js'
import { hostnameAdminText } from './hostname-text.js'
import { testAdvice } from './test-advice.js'

const names = Object.fromEntries(providers.map(([id, en, zh]) => [id, [en, zh]]))
const states = {
  passed: ['green', 'Passed', '通过'],
  failed: ['red', 'Failed', '失败'],
  waiting: ['default', 'Waiting', '等待'],
  checking: ['processing', 'Checking', '检查中'],
  shown: ['blue', 'Shown; confirmed once completed', '已显示，完成后确认可用'],
  closed: ['blue', 'On the page, its content cannot be read here; confirmed once completed', '已出现在页面上，此处无法读取其内容，完成后确认可用'],
  stalled: ['orange', 'No progress for 2 minutes', '已超过 2 分钟没有进展'],
  local: ['default', 'Not needed (local)', '无需（本地）'],
  unchecked: ['default', 'Not checked', '未检查'],
  unknown: ['orange', 'No clear answer', '未得到明确结果']
}
const stages = [
  ['connectivity', 'Provider reachable from this server', '服务器可访问验证平台'],
  ['sdk', 'Provider\'s script runs in the browser', '平台脚本已在浏览器中运行'],
  ['widget', 'Widget usable', '验证组件可用'],
  ['challenge', 'Challenge completed by you', '您已完成验证操作'],
  ['token', 'Answer handed over by the widget', '组件已返回验证结果'],
  ['verification', 'Token accepted by the provider when this server asked', '服务端已向平台核验通过']
]
const codes = {
  'credentials-rejected': ['the provider rejects the saved credentials', '平台拒绝了已保存的密钥'],
  'timeout': ['no answer in time', '未在规定时间内响应'],
  'network': ['network error', '网络错误'],
  'rejected': ['the provider did not accept this answer', '平台未接受此次验证结果']
}

export default function TestStages({ result, lang }) {
  const zh = lang === 'zh'
  const t = (en, cn) => zh ? cn : en
  if (!result?.parts?.length) return null
  const badge = (state) => {
    const [color, en, cn] = states[state] || states.unknown
    return <Tag color={color}>{t(en, cn)}</Tag>
  }
  const reason = code => !code ? '' : codes[code] ? t(...codes[code]) : captchaErrorText(code, lang) || code
  return (
    <div className="console-test-stages">
      <div className="console-policy-row"><span>{t('Saved configuration is valid', '已保存的配置有效')}</span>{badge(result.configuration)}</div>
      {result.parts.map(part => (
        <div key={part.key} className="console-test-part">
          <strong>{names[part.provider] ? t(...names[part.provider]) : part.provider}</strong>
          {stages.map(([id, en, cn]) => <div className="console-policy-row" key={id}><span>{t(en, cn)}{part[id + 'Code'] && part[id] !== 'passed' ? <small> · {reason(part[id + 'Code'])}</small> : null}</span>{badge(part[id])}</div>)}
          {[part.widgetCode, part.challengeCode, part.verificationCode].some(isHostnameError)
            ? <Alert showIcon type="error" message={hostnameAdminText[zh ? 1 : 0]} />
            : testAdvice(part, result.complete) && <Alert showIcon type={result.complete === 'stalled' ? 'info' : 'warning'} message={t(...testAdvice(part, result.complete))} />}
        </div>
      ))}
      <div className="console-policy-row"><strong>{t('Complete end-to-end verification', '完整的端到端验证')}</strong>{badge(result.complete)}</div>
      {result.complete === 'passed' && <Alert showIcon type="success" message={t('Server verification passed, configuration revision ', '服务端验证通过，配置版本 ') + result.revision} />}
    </div>
  )
}
