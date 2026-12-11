import React from './host.js'
import { turnstileErrorText } from './turnstile-errors.js'
import { useState } from './host.js'
import { Button, Input } from './host.js'
import AltchaCaptcha from './altcha-captcha.jsx'
import CloudCaptcha from './cloud-captcha.jsx'
import NativeCaptcha from './native-captcha.jsx'
import TencentCaptcha from './tencent-captcha.jsx'
import GeeTestCaptcha from './geetest-captcha.jsx'
import CaptchaStatus from './captcha-status.jsx'
import { ReloadOutlined, CloseCircleOutlined } from './icons.jsx'
import Slider from './legacy-slider.jsx'
import { providers } from './security-form-fields.js'
import { captchaDisplay } from './captcha-display.js'

export function captchaParts(challenge) {
  if (!challenge || challenge.type === 'none') return []
  return challenge.type === 'multiple' ? challenge.challenges : [challenge]
}

export const answerKey = part => part.answerKey || part.type

export function partComplete(part, answers) {
  if (part.type === 'slider') return Number.isInteger(answers.slider) && answers.slider >= 0 && answers.slider <= part.width - part.pieceWidth
  if (part.type === 'image') return typeof answers.image === 'string' && /^[A-HJ-NP-Z2-9]{5}$/i.test(answers.image)
  return Object.hasOwn(answers, answerKey(part)) && !!answers[answerKey(part)] && typeof answers[answerKey(part)] === 'object'
}

export function captchaComplete(challenge, answers) {
  const parts = captchaParts(challenge)
  return parts.length > 0 && parts.every(part => partComplete(part, answers))
}

export function captchaPayload(challenge, answers) {
  return challenge?.type === 'multiple' ? answers : answers[challenge?.answerKey || challenge?.type]
}

const tianaiNames = {
  SLIDER: ['Slider puzzle', '滑块拼图'],
  ROTATE: ['Rotation', '旋转验证'],
  CONCAT: ['Image reconstruction', '滑动还原'],
  WORD_IMAGE_CLICK: ['Word click', '文字点选'],
  POW: ['Proof of work', '工作量证明']
}
const names = Object.fromEntries(providers.map(([id, en, cn]) => [id, [en, cn]]))

export default function CaptchaGroup({ challenge, answers, setAnswers, lang, onError, onRefresh, disabled, labels, mode, test = false, progress, allowRefresh = test }) {
  const parts = captchaParts(challenge).map(p => progress?.replacements?.[answerKey(p)] || p)
  const independent = !!progress && challenge?.type === 'multiple'
  const [imageDraft, setImageDraft] = useState('')
  const [sliderDraft, setSliderDraft] = useState(null)
  const update = (type, value) => setAnswers(previous => ({ ...previous, [type]: value }))
  const reset = (type) => {
    setAnswers((previous) => {
      const next = { ...previous }
      delete next[type]
      return next
    })
  }
  const error = (type, code) => {
    reset(type)
    if (independent) progress.markPartFailed?.(type, code)
    else onError(code)
  }
  return (
    <div className="plus-captcha-group">
      {parts.length > 1 && (
        <div className="plus-captcha-progress" role="status">{lang === 'zh' ? '必须完成全部验证码' : 'Complete every CAPTCHA'} · {(progress ? progress.verified.length : parts.filter(p => partComplete(p, answers)).length)}/{parts.length}</div>
      )}
      {progress?.failed
        ? <div className="plus-captcha-failed" role="alert"><CloseCircleOutlined /> {turnstileErrorText(progress.error, lang) || (lang === 'zh' ? '验证码错误或已过期，请刷新重试' : 'Verification failed or expired. Refresh to retry.')}</div>
        : parts.map((part) => {
            const key = answerKey(part)
            const display = captchaDisplay(part.type, progress, key, partComplete(part, answers))
            const widgetDisabled = disabled || display === 'native-pending' || display === 'native-verified'
            return (
              <div key={part.id} className="plus-captcha-part">
                {(test || parts.length > 1) && <div className="plus-captcha-name">{names[part.type]?.[lang === 'zh' ? 1 : 0] || part.type}{part.type === 'tianai' && (part.challenge?.type || part.subtype) ? ' · ' + (tianaiNames[part.challenge?.type || part.subtype]?.[lang === 'zh' ? 1 : 0] || part.challenge?.type || part.subtype) : ''}</div>}
                {display === 'verified'
                  ? <CaptchaStatus type={part.type} lang={lang} state="verified" />
                  : display === 'native-restored'
                    ? <span className="plus-captcha-complete" role="status">{lang === 'zh' ? '服务端验证通过' : 'Verified by server'}</span>
                    : display === 'native-retrying'
                      ? <span role="status">{lang === 'zh' ? '正在重新获取验证码…' : 'Preparing a new challenge…'}</span>
                      : display === 'loading'
                        ? <CaptchaStatus type={part.type} lang={lang} state="loading" />
                        : independent && progress.failedParts?.includes(answerKey(part))
                          ? (
                              <CaptchaStatus
                                type={part.type}
                                lang={lang}
                                state="failed"
                                detail={turnstileErrorText(progress.partErrors?.[answerKey(part)], lang) || (progress.partErrors?.[answerKey(part)] && /^tencent-10[0-9]{2}$/.test(progress.partErrors[answerKey(part)]) ? (lang === 'zh' ? '腾讯 SDK 返回错误（' : 'Tencent SDK error (') + progress.partErrors[answerKey(part)].slice(8) + ')' : lang === 'zh' ? '此项验证失败或过期' : 'This verification failed or expired')}
                                disabled={disabled || !!progress.pending || !!progress.retrying || progress.retryAt > Date.now()}
                                onClick={() => {
                                  if (part.type === 'image') setImageDraft('')
                                  if (part.type === 'slider') setSliderDraft(null)
                                  progress.retryPart(answerKey(part))
                                }}
                              />
                            )
                          : part.deferred && ['tianai', 'slider'].includes(part.type)
                            ? <CaptchaStatus type={part.type} lang={lang} state="waiting" disabled={disabled || !progress?.retryPart || !!progress?.pending || !!progress?.retrying || progress?.retryAt > Date.now()} onClick={() => progress.retryPart(answerKey(part))} />
                            : part.type === 'slider'
                              ? <><Slider part={part} lang={lang} disabled={disabled} value={progress ? sliderDraft : answers.slider} setValue={v => progress ? setSliderDraft(v) : update('slider', v)} />{progress && <Button disabled={disabled || !partComplete(part, { slider: sliderDraft })} onClick={() => update('slider', sliderDraft)}>{lang === 'zh' ? '验证' : 'Verify slider'}</Button>}</>
                              : part.type === 'image'
                                ? (
                                    <div className="plus-character-row">
                                      <Input aria-label={lang === 'zh' ? '请输入图片中的字符' : 'Enter the characters in the image'} placeholder={lang === 'zh' ? '验证码' : 'Code'} value={progress ? imageDraft : answers.image || ''} maxLength={progress ? 32 : 5} autoComplete="off" spellCheck={false} disabled={disabled} onChange={e => progress ? setImageDraft(e.target.value) : update('image', e.target.value)} />
                                      <button type="button" title={allowRefresh ? labels.refreshCaptcha : undefined} aria-label={allowRefresh ? labels.refreshCaptcha : (lang === 'zh' ? '字符验证码图片' : 'Character CAPTCHA image')} disabled={disabled || !allowRefresh} onClick={onRefresh}><img src={part.image} alt={lang === 'zh' ? '字符验证码图片' : 'Character CAPTCHA image'} /></button>
                                      {progress && <Button size="small" aria-label={lang === 'zh' ? '核验字符验证码' : 'Verify characters'} disabled={disabled || !imageDraft.trim()} onClick={() => update('image', imageDraft)}>{lang === 'zh' ? '验证' : 'Verify'}</Button>}
                                    </div>
                                  )
                                : part.type === 'altcha'
                                  ? <AltchaCaptcha challenge={part} lang={lang} disabled={disabled} onProof={proof => update(answerKey(part), proof)} onError={() => error(answerKey(part))} />
                                  : part.type === 'tencent'
                                    ? <TencentCaptcha challenge={part} lang={lang} disabled={widgetDisabled} onProof={proof => update(answerKey(part), proof)} onError={code => error(answerKey(part), code)} />
                                    : part.type === 'geetest'
                                      ? <GeeTestCaptcha challenge={part} lang={lang} disabled={widgetDisabled} onProof={proof => update(answerKey(part), proof)} onError={code => error(answerKey(part), code)} />
                                      : ['turnstile', 'hcaptcha', 'recaptcha'].includes(part.type)
                                          ? <NativeCaptcha onReset={() => reset(answerKey(part))} challenge={part} lang={lang} mode={mode} disabled={widgetDisabled} onProof={proof => update(answerKey(part), proof)} onError={code => error(answerKey(part), code)} refreshLabel={labels.refreshCaptcha} onRefresh={allowRefresh ? onRefresh : () => {}} />
                                          : <CloudCaptcha challenge={part} lang={lang} disabled={disabled} onProof={proof => update(answerKey(part), proof)} onError={code => error(answerKey(part), code)} verified={!!answers[answerKey(part)]} refreshLabel={labels.refreshCaptcha} onRefresh={independent ? () => error(answerKey(part)) : onRefresh} />}
              </div>
            )
          })}
      {allowRefresh && (progress || !(parts.length === 1 && parts[0].type === 'image')) && <Button type="link" size="small" className="plus-captcha-refresh" icon={<ReloadOutlined />} disabled={disabled} onClick={onRefresh}>{labels.refreshCaptcha}</Button>}
    </div>
  )
}
