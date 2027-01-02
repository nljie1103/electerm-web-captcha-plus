// Generated from Plus web-login.jsx; official host adapter only.
import React, { setHost, useState, useEffect, useRef, Button, Input, Radio, Spin, Typography } from './ui/host.js'
import { ArrowRightOutlined, EyeOutlined, EyeInvisibleOutlined } from './ui/icons.jsx'
import CaptchaGroup from './ui/captcha-group.jsx'
import useCaptchaVerification from './ui/use-captcha-verification.js'
import { captchaErrorText } from './ui/captcha-errors.js'
import { captchaParts } from './ui/captcha-parts.js'
import { returnPath } from './ui/console-return.js'
import { loginLang, loginText } from './ui/login-i18n.js'
import { canRefreshVerification, mfaExpiresAt, loginServiceError } from './ui/login-state.js'
import { deadlines, postJson } from './ui/request.js'
import { prefetchSdks } from './ui/sdk-loader.js'
import { loadAltcha } from './ui/altcha-widget.js'
import { preloadFrame } from './ui/tianai-frame.js'
import useCooldown, { useVisible } from './ui/use-cooldown.js'
import styles from './ui/login.css'

// What a challenge will need, fetched as soon as the challenge is known:
// nothing here waits for another part, and nothing is fetched for a provider
// the challenge does not name.
function prefetch(challenge, lang) {
  const parts = captchaParts(challenge)
  prefetchSdks(parts, lang)
  if (parts.some(part => part.type === 'altcha')) loadAltcha(lang).catch(() => {})
}

// early: the first challenge, already requested by ui/entry.js (a promise of
// an answer as ui/request.js gives it). It is used once, by the first form.
export function createForm(host, early = null) {
  let first = early
  early?.then(({ ok, data }) => ok && prefetch(data, loginLang())).catch(() => {})
  return function PlusLogin({ lang, busy, url }) {
    setHost({ ...host, url })
    const [sending, setSending] = useState(false)
    const logining = busy || sending, fetchingUser = false
    const pendingPassword = useRef('')
    const retryAfter = useRef(1)
    const captchaConsumed = useRef(false)
    const refusedCaptcha = useRef(null)
    useEffect(() => {
      const node = document.createElement('style')
      node.textContent = styles
      document.head.append(node)
      return () => {
        node.remove()
        pendingPassword.current = ''
      }
    }, [])
    async function signIn(body) {
      try {
        let answer
        for (let repeats = 0; ; repeats++) {
          answer = await postJson(url('/api/login'), body, { timeoutMs: deadlines.login })
          // Electerm Web checks one sign-in at a time for all visitors of a
          // proxy, and refuses the others before anything has looked at them.
          if (answer.status !== 429 || answer.data || answer.retryAfter !== 1 || repeats === 3) break
          await new Promise(resolve => setTimeout(resolve, 1000))
        }
        const { status, ok, data: detail, retryAfter: seconds } = answer
        captchaConsumed.current = false
        if (status === 202) return detail || 'loginFailed'
        if (!ok) {
          captchaConsumed.current = detail?.captchaConsumed === true
          if (status === 429) {
            retryAfter.current = Math.max(1, Math.min(86400, seconds || 1))
            return 'tooManyAttempts'
          }
          // Not the password: a CAPTCHA expired on the way, or the server no
          // longer knows this challenge.
          if (status === 401 && ['captcha-expired', 'captcha-required'].includes(detail?.error)) {
            refusedCaptcha.current = detail
            return 'incorrectCaptcha'
          }
          if (status === 401) return detail?.error === 'mfa-expired' ? 'mfaExpired' : body.challengeId ? 'incorrectMfa' : 'incorrectPassword'
          if (status === 503) {
            if (detail?.error === 'server-busy') retryAfter.current = Math.max(1, Math.min(3600, seconds || 5))
            return loginServiceError(detail?.error)
          }
          return 'loginFailed'
        }
        pendingPassword.current = ''
        const back = returnPath(window.location.hash, url)
        if (back) window.location.replace(back)
        else window.location.reload()
        return ''
      } catch (error) { return error.name === 'TimeoutError' ? 'loginTimeout' : 'loginFailed' }
    }
    const [passwordVisible, setPasswordVisible] = useState(false)
    const [error, setError] = useState('')
    const [captchaError, setCaptchaError] = useState('')
    const [captcha, setCaptcha] = useState(null)
    const [captchaAnswer, setCaptchaAnswer] = useState({})
    const [captchaLoading, setCaptchaLoading] = useState(false)
    const [captchaLoadFailed, setCaptchaLoadFailed] = useState(false)
    const cooldown = useCooldown()
    const retrySeconds = cooldown.seconds
    const visible = useVisible()
    const [pending, setPending] = useState(null)
    const [emailCode, setEmailCode] = useState('')
    const [totpCode, setTotpCode] = useState('')
    const [mfaMethod, setMfaMethod] = useState('totp')
    const alternative = pending?.mode === 'any'
    const showEmail = pending?.email && (!alternative || mfaMethod === 'email')
    const showTotp = pending?.totp && (!alternative || mfaMethod === 'totp')
    const emailReady = showEmail && (!alternative || pending.emailSent)
    const validEmail = emailCode.length === 6 && !/[^0-9]/.test(emailCode)
    const validTotp = (totpCode.length === 6 && !/[^0-9]/.test(totpCode))
      || (pending?.recovery && totpCode.length === 32 && !/[^a-f0-9]/.test(totpCode))
    const mfaReady = (!showEmail || (emailReady && validEmail)) && (!showTotp || validTotp)

    const captchaEnabled = captcha ? captcha.type !== 'none' : false
    const mode = document.querySelector('.login-page')?.dataset.theme || 'dark'
    const passwordInput = useRef(null)
    const submitting = useRef(false)
    const refreshing = useRef(false)
    const refreshAfterCooldown = useRef(false)
    // One request follows a refused one by itself. When that is refused as
    // well, the next one is the visitor's.
    const repeatedItself = useRef(false)
    const mfaDeadline = useRef(0)

    const t = loginText(lang)
    const captchaProgress = useCaptchaVerification(captcha, captchaAnswer, setCaptchaAnswer, () => anotherChallenge(), url)
    const canRefresh = canRefreshVerification({ loading: captchaLoading, busy: logining, retrySeconds, loadFailed: captchaLoadFailed, failed: captchaProgress.failed, challenge: captcha })
    const captchaReady = !!captcha && !captchaLoading && (!captchaEnabled || (!!captchaProgress.receipt && captchaProgress.expires > Date.now()))

    const refreshCaptcha = async (force = false) => {
      if (refreshing.current || cooldown.active() || (force !== true && !canRefresh)) return
      refreshing.current = true
      setCaptchaLoading(true)
      setCaptchaError('')
      setCaptchaLoadFailed(false)
      setCaptcha(null)
      setCaptchaAnswer({})
      try {
        const pendingFirst = first
        first = null
        const { status, ok, data, retryAfter: seconds } = await (pendingFirst || postJson(url('/api/login/challenge'), { browser: true, refresh: true }, { timeoutMs: deadlines.challenge }))
        const busy = status === 503 && data?.error === 'server-busy'
        if (status === 429 || busy) {
          cooldown.start(Math.min(3600, seconds || 60))
          setCaptchaError(busy ? 'serverBusy' : 'captchaRateLimited')
          setCaptchaLoadFailed(true)
          refreshAfterCooldown.current = !repeatedItself.current
          repeatedItself.current = true
          return
        }
        if (status === 403 && data?.error === 'hostname-not-authorized') {
          setCaptchaLoadFailed(true)
          setCaptchaError(data.error)
          return
        }
        if (!ok || typeof data?.type !== 'string') throw new Error('CAPTCHA')
        prefetch(data, lang)
        const tianai = captchaParts(data).find(part => part.type === 'tianai')
        if (tianai) preloadFrame(tianai)
        repeatedItself.current = false
        setCaptcha(data)
        setCaptchaAnswer({})
      } catch (error) {
        setCaptchaLoadFailed(true)
        setCaptchaError(error.name === 'TimeoutError' ? 'request-timeout' : 'captchaUnavailable')
      } finally {
        refreshing.current = false
        setCaptchaLoading(false)
      }
    }

    // The server no longer knows the challenge on show. During a cooldown the
    // new one follows as soon as it may be asked for.
    const anotherChallenge = () => {
      if (cooldown.active()) refreshAfterCooldown.current = true
      else refreshCaptcha(true)
    }

    useEffect(() => {
      refreshCaptcha(true)
    }, [])

    useEffect(() => {
      if (refreshAfterCooldown.current && visible && !pending && !logining && !captchaLoading && !cooldown.active()) {
        refreshAfterCooldown.current = false
        refreshCaptcha(true)
      }
    }, [retrySeconds, visible, pending, logining, captchaLoading])

    const restart = (expired = false) => {
      pendingPassword.current = ''
      mfaDeadline.current = 0
      setPending(null)
      setMfaMethod('totp')
      setPasswordVisible(false)
      setEmailCode('')
      setTotpCode('')
      setError(expired === true ? 'mfaExpired' : '')
      anotherChallenge()
    }

    useEffect(() => {
      if (!pending || logining) return
      const expire = () => restart(true)
      const timer = setTimeout(expire, Math.max(0, mfaDeadline.current - Date.now()))
      return () => clearTimeout(timer)
    }, [pending, logining])

    const requestEmail = async () => {
      if (!alternative || !pending || submitting.current || cooldown.active()) return
      submitting.current = true
      setSending(true)
      setError('')
      try {
        const result = await signIn({ password: pendingPassword.current, challengeId: pending.challengeId, mfaAction: 'send-email' })
        if (result && typeof result === 'object') {
          mfaDeadline.current = mfaExpiresAt(result.expiresInMs)
          setPending(result)
        } else {
          if (result === 'mfaExpired') restart(true)
          else setError(result || 'loginFailed')
          if (result === 'tooManyAttempts') cooldown.start(retryAfter.current)
        }
      } finally {
        submitting.current = false
        setSending(false)
      }
    }

    const handleSubmit = async () => {
      if (logining || fetchingUser || submitting.current || cooldown.active() || (pending && !mfaReady)) return
      // Read the native field at submit time. Browser password managers may
      // autofill without dispatching input/change events. Never gate CAPTCHA
      // readiness on a cached password value.
      const password = pending ? '' : passwordInput.current?.value || ''
      if (!pending && !password) {
        return setError('passwordRequired')
      }
      if (!pending && !captchaReady) {
        return setError('captchaRequired')
      }
      submitting.current = true
      setSending(true)
      setError('')
      try {
        const result = await signIn(pending
          ? { password: pendingPassword.current, challengeId: pending.challengeId, emailCode, totpCode, ...(alternative ? { mfaMethod } : {}) }
          : { password, captchaId: captcha?.id, captchaReceipt: captchaProgress.receipt })
        if (result && typeof result === 'object') {
          mfaDeadline.current = mfaExpiresAt(result.expiresInMs)
          if (!pending) pendingPassword.current = password
          setPending(result)
          setMfaMethod('totp')
          setPasswordVisible(false)
          setCaptcha(null)
          setCaptchaAnswer({})
        } else if (result) {
          setError(result)
          if (result === 'tooManyAttempts') cooldown.start(retryAfter.current)
          if (!pending && result === 'tooManyAttempts' && captchaConsumed.current) {
            setCaptcha(null)
            setCaptchaAnswer({})
            refreshAfterCooldown.current = true
          }
          if (pending && result === 'mfaExpired') restart(true)
          if (pending && result === 'incorrectMfa') {
            setEmailCode('')
            setTotpCode('')
          }
          if (!pending && result === 'incorrectCaptcha') {
            // Only what expired is repeated, as long as the server still has
            // the other parts.
            if (!captchaProgress.refused?.(refusedCaptcha.current)) await refreshCaptcha(true)
          } else if (!pending && result === 'incorrectPassword') {
          // The verified challenge was consumed (or is invalid). Request one
          // replacement immediately, subject to the existing server limits.
            await refreshCaptcha(true)
          } else if (!pending && result !== 'tooManyAttempts') {
            setCaptcha(null)
            setCaptchaLoadFailed(true)
          }
        }
      } finally {
        submitting.current = false
        setSending(false)
      }
    }

    return (
      <div className="pd2x aligncenter">
        {pending
          ? (
              <div className="login-verification">
                {alternative && (
                  <Radio.Group
                    value={mfaMethod}
                    disabled={logining}
                    onChange={(e) => {
                      setMfaMethod(e.target.value)
                      setError('')
                      setEmailCode('')
                      setTotpCode('')
                    }}
                  >
                    <Radio value="totp">{lang === 'zh' ? '身份验证器' : 'Authenticator'}</Radio>
                    <Radio value="email">{lang === 'zh' ? '邮箱验证' : 'Email'}</Radio>
                  </Radio.Group>
                )}
                {showEmail && alternative && !pending.emailSent && (
                  <Button block disabled={logining || retrySeconds > 0} onClick={requestEmail}>{lang === 'zh' ? '发送邮箱验证码' : 'Send email code'}</Button>
                )}
                {emailReady && (
                  <Input aria-label={t.emailCode} placeholder={t.emailCode} value={emailCode} inputMode="numeric" autoComplete="one-time-code" maxLength={6} onChange={e => setEmailCode(e.target.value)} onPressEnter={handleSubmit} />
                )}
                {showTotp && (
                  <Input aria-label={t.totpCode} placeholder={pending.recovery ? (lang === 'zh' ? '六位验证码或恢复码' : 'Authenticator or recovery code') : t.totpCode} value={totpCode} inputMode={pending.recovery ? 'text' : 'numeric'} autoComplete="one-time-code" maxLength={pending.recovery ? 32 : 6} onChange={e => setTotpCode(e.target.value)} onPressEnter={handleSubmit} />
                )}
                <Button type="primary" block disabled={logining || fetchingUser || !mfaReady || retrySeconds > 0} onClick={handleSubmit}>{t.signIn}</Button>
                <Button type="link" disabled={logining} onClick={restart}>{t.backToLogin}</Button>
              </div>
            )
          : (
              <>
                <form
                  className="plus-password-form"
                  onSubmit={(event) => {
                    event.preventDefault()
                    handleSubmit()
                  }}
                >
                  <div className="plus-password-field">
                    <input
                      ref={passwordInput}
                      name="password"
                      type={passwordVisible ? 'text' : 'password'}
                      autoComplete="current-password"
                      aria-label={t.password}
                      aria-describedby={error ? 'login-error' : undefined}
                      aria-invalid={error === 'passwordRequired' || error === 'incorrectPassword'}
                      readOnly={logining || fetchingUser}
                      onInput={() => setError('')}
                      placeholder={t.password}
                    />
                    <button
                      type="button"
                      className="plus-password-visibility"
                      aria-label={passwordVisible ? (lang === 'zh' ? '隐藏密码' : 'Hide password') : (lang === 'zh' ? '显示密码' : 'Show password')}
                      aria-pressed={passwordVisible}
                      onClick={() => setPasswordVisible(value => !value)}
                    >{passwordVisible ? <EyeOutlined /> : <EyeInvisibleOutlined />}
                    </button>
                  </div>
                  <Button
                    htmlType="submit"
                    aria-label={t.signIn}
                    icon={<ArrowRightOutlined />}
                    disabled={logining || fetchingUser || !captchaReady || retrySeconds > 0}
                  />
                </form>
                {captcha?.ipWhitelisted === true && <Typography.Text type="secondary">{lang === 'zh' ? '当前 IP 已命中白名单，仅需登录密码' : 'Trusted IP matched. Only the login password is required.'}</Typography.Text>}
                {!captcha && !captchaEnabled && canRefresh && <Button type="link" onClick={() => refreshCaptcha()}>{t.refreshCaptcha}</Button>}
                {captchaLoading && <Typography.Text type="secondary" role="status"><Spin size="small" /> {t.loadingCaptcha}</Typography.Text>}
                {captchaEnabled && (
                  <CaptchaGroup
                    key={captcha?.id}
                    allowRefresh={canRefresh}
                    progress={captchaProgress}
                    challenge={captcha}
                    answers={captchaAnswer}
                    setAnswers={setCaptchaAnswer}
                    lang={lang}
                    mode={mode}
                    onRefresh={() => refreshCaptcha()}
                    disabled={captchaLoading || logining}
                    labels={t}
                  />
                )}
              </>
            )}
        {retrySeconds > 0 && <Typography.Text type="secondary">{lang === 'zh' ? '请等待 ' + retrySeconds + ' 秒再试' : 'Retry in ' + retrySeconds + ' seconds'}</Typography.Text>}
        {error && (
          <div id="login-error" role="alert">
            <Typography.Text type="danger">{t[error] || t.loginFailed}</Typography.Text>
          </div>
        )}
        {captchaError && (
          <div id="captcha-error" role="alert">
            <Typography.Text type="danger">{captchaErrorText(captchaError, lang) || t[captchaError] || t.captchaUnavailable}</Typography.Text>
          </div>
        )}
      </div>
    )
  }
}
