// Every part of a challenge, each with its own state (captcha-controller.js).
// A part is never missing from the page: it shows its widget, what it is
// doing, or what the visitor can do about it. A vendor's widget is shown as
// the vendor made it; nothing of this extension lies on top of it.
import React from './host.js'
import { captchaErrorText } from './captcha-errors.js'
import { useState } from './host.js'
import { Button, Input } from './host.js'
import AltchaCaptcha from './altcha-captcha.jsx'
import CloudCaptcha from './cloud-captcha.jsx'
import NativeCaptcha from './native-captcha.jsx'
import TencentCaptcha from './tencent-captcha.jsx'
import GeeTestCaptcha from './geetest-captcha.jsx'
import CaptchaStatus, { Remaining, SlowNote } from './captcha-status.jsx'
import { CheckCircleOutlined, CloseCircleOutlined, ReloadOutlined } from './icons.jsx'
import Slider from './legacy-slider.jsx'
import { providers } from './provider-names.js'
import { answerKey, captchaParts, partComplete } from './captcha-parts.js'
import { captchaDisplay, commercialCaptcha } from './captcha-display.js'

const tianaiNames = {
  SLIDER: ['Slider puzzle', '滑块拼图'],
  ROTATE: ['Rotation', '旋转验证'],
  CONCAT: ['Image reconstruction', '滑动还原'],
  WORD_IMAGE_CLICK: ['Word click', '文字点选'],
  POW: ['Proof of work', '工作量证明']
}
const names = Object.fromEntries(providers.map(([id, en, cn]) => [id, [en, cn]]))
const widgets = { turnstile: NativeCaptcha, hcaptcha: NativeCaptcha, recaptcha: NativeCaptcha, tencent: TencentCaptcha, geetest: GeeTestCaptcha }

function partName(part, zh) {
  const index = zh ? 1 : 0
  if (part.fallback) {
    const original = names[part.original]?.[index]
    return (zh ? '备用字符验证码' : 'Fallback character CAPTCHA') + (original ? (zh ? '（代替 ' + original + '）' : ' (instead of ' + original + ')') : '')
  }
  const subtype = part.type === 'tianai' && (part.challenge?.type || part.subtype)
  return (names[part.type]?.[index] || part.type) + (subtype ? ' · ' + (tianaiNames[subtype]?.[index] || subtype) : '')
}

// What stands below a vendor's widget while this server checks its answer,
// and once it has accepted it.
function VendorState({ display, record, lang }) {
  const zh = lang === 'zh'
  if (display === 'native-pending') return <small className="plus-captcha-note" role="status">{zh ? '正在核验…' : 'Checking…'}</small>
  if (display === 'native-verified') return <small className="plus-captcha-note plus-captcha-complete" role="status"><CheckCircleOutlined /> {zh ? '服务端验证通过' : 'Verified by server'} <Remaining until={record?.expiresAt} lang={lang} /></small>
  return null
}

function CaptchaPart({ part, progress, answers, submit, clear, lang, mode, disabled }) {
  const zh = lang === 'zh'
  const key = answerKey(part)
  const record = progress.parts?.[key]
  const [draft, setDraft] = useState(null)
  // The vendor's widget says "expired" about its own token, which was used
  // long ago, while this server's verification still counts.
  const [spent, setSpent] = useState(null)
  const display = captchaDisplay(part.type, progress, key, partComplete(part, answers))
  const held = disabled || progress.retryAt > Date.now() || record?.retryAt > Date.now()
  const retry = () => {
    setDraft(null)
    progress.retryPart?.(key)
  }
  const loaded = () => progress.partLoaded?.(key, part.id)
  const ready = seen => progress.partReady?.(key, part.id, seen)
  const fail = (code) => {
    clear(key)
    progress.markPartFailed?.(key, code, part.id)
  }

  if (display === 'verified') return <CaptchaStatus type={part.type} lang={lang} state="verified" until={record?.expiresAt} />
  if (display === 'native-restored' || (display === 'native-verified' && spent === part.id)) return <CaptchaStatus type={part.type} lang={lang} state="verified" until={record?.expiresAt} />
  if (display === 'native-retrying') return <small className="plus-captcha-note" role="status">{zh ? '正在重新获取验证码…' : 'Preparing a new challenge…'}</small>
  if (display === 'loading') {
    if (progress.pending?.includes(key)) return <CaptchaStatus type={part.type} lang={lang} state="verifying" />
    return <CaptchaStatus type={part.type} lang={lang} state="loading" detail={part.waking ? (zh ? '正在启动验证码服务，首次加载需要几秒钟' : 'Starting the verification service; the first load takes a few seconds') : undefined} />
  }
  if (progress.failedParts?.includes(key)) {
    const expired = record?.phase === 'expired'
    const detail = captchaErrorText(progress.partErrors?.[key], lang)
    return <CaptchaStatus type={part.type} lang={lang} state={expired ? 'expired' : 'failed'} detail={expired ? undefined : detail || (zh ? '此项验证未通过' : 'This verification failed')} disabled={held} onClick={retry} />
  }
  if (part.deferred) return <CaptchaStatus type={part.type} lang={lang} state="waiting" disabled={held || !progress.retryPart} onClick={retry} />

  const Widget = widgets[part.type]
  if (Widget) {
    return (
      <>
        <Widget challenge={part} lang={lang} mode={mode} disabled={disabled || display !== 'widget'} onLoaded={loaded} onReady={ready} onProof={proof => submit(key, proof)} onError={fail} onExpired={() => setSpent(part.id)} />
        <SlowNote active={record?.phase === 'initializing'} lang={lang} />
        <VendorState display={display} record={record} lang={lang} />
      </>
    )
  }
  if (part.type === 'altcha') return <AltchaCaptcha challenge={part} lang={lang} disabled={disabled} onReady={ready} onProof={proof => submit(key, proof)} onError={fail} />
  if (part.type === 'slider') {
    return (
      <>
        <Slider part={part} lang={lang} disabled={disabled} value={draft} setValue={setDraft} />
        <Button disabled={disabled || !partComplete(part, { slider: draft })} onClick={() => submit(key, draft)}>{zh ? '验证' : 'Verify slider'}</Button>
      </>
    )
  }
  if (part.type === 'image') {
    const value = draft || ''
    const another = zh ? '换一张' : 'New image'
    return (
      <>
        <div className="plus-character-row">
          <Input aria-label={zh ? '请输入图片中的字符' : 'Enter the characters in the image'} placeholder={zh ? '验证码' : 'Code'} value={value} maxLength={32} autoComplete="off" spellCheck={false} disabled={disabled} onChange={e => setDraft(e.target.value)} />
          <button type="button" className="plus-character-image" title={another} aria-label={zh ? '字符验证码图片，点击换一张' : 'Character CAPTCHA image, click for a new one'} disabled={held} onClick={retry}><img src={part.image} alt={zh ? '字符验证码图片' : 'Character CAPTCHA image'} onLoad={ready} onError={() => fail('widget-error')} /></button>
          <Button size="small" aria-label={zh ? '核验字符验证码' : 'Verify characters'} disabled={disabled || !value.trim()} onClick={() => submit(key, value)}>{zh ? '验证' : 'Verify'}</Button>
        </div>
        <Button type="link" size="small" className="plus-character-refresh" icon={<ReloadOutlined />} disabled={held} onClick={retry}>{another}</Button>
      </>
    )
  }
  return <CloudCaptcha challenge={part} lang={lang} disabled={disabled} onReady={ready} onProof={proof => submit(key, proof)} onError={fail} onRefresh={retry} />
}

export default function CaptchaGroup({ challenge, answers, setAnswers, lang, onRefresh, disabled, labels, mode, test = false, progress, allowRefresh = false }) {
  const zh = lang === 'zh'
  const parts = captchaParts(challenge).map(part => progress.replacements?.[answerKey(part)] || part)
  const submit = (key, value) => setAnswers(previous => ({ ...previous, [key]: value }))
  const clear = key => setAnswers((previous) => {
    const next = { ...previous }
    delete next[key]
    return next
  })
  return (
    <div className="plus-captcha-group">
      {(challenge?.fallback === true || parts.some(part => part.fallback === true)) && (
        <div className="plus-captcha-fallback" role="status">{zh ? '部分验证码服务暂时不可用，已临时切换至备用验证方式。' : 'A verification service is temporarily unavailable. An alternative verification method is being used.'}</div>
      )}
      {parts.length > 1 && (
        <div className="plus-captcha-progress" role="status">{zh ? '必须完成全部验证码' : 'Complete every CAPTCHA'} · {progress.verified.length}/{parts.length}</div>
      )}
      {progress.failed
        // The whole challenge ended on the server; the caller asks for another.
        ? <div className="plus-captcha-failed" role="alert"><CloseCircleOutlined /> {zh ? '验证码已失效，正在重新获取；如未自动刷新，请点击刷新。' : 'This verification is no longer valid. Getting a new one; refresh if nothing happens.'}</div>
        : parts.map((part) => {
            const key = answerKey(part)
            const record = progress.parts?.[key]
            return (
              <div key={key} className="plus-captcha-part" data-captcha={key} data-state={record?.phase}>
                {(test || parts.length > 1 || part.fallback) && <div className="plus-captcha-name">{partName(part, zh)}</div>}
                {record?.note === 'captcha-expired' && ['initializing', 'ready'].includes(record.phase) && commercialCaptcha(part.type) && <small className="plus-captcha-note plus-captcha-expired" role="status">{captchaErrorText(record.note, lang)}</small>}
                {/* A new part ID is a new challenge: nothing of the old one stays. */}
                <CaptchaPart key={part.id} part={part} progress={progress} answers={answers} submit={submit} clear={clear} lang={lang} mode={mode} disabled={disabled} />
              </div>
            )
          })}
      {allowRefresh && <Button type="link" size="small" className="plus-captcha-refresh" icon={<ReloadOutlined />} disabled={disabled} onClick={onRefresh}>{labels.refreshCaptcha}</Button>}
    </div>
  )
}
