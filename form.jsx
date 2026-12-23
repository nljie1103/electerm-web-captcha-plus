// Generated from Plus web-login.jsx; official host adapter only.
import React, { setHost, useState, useEffect, useRef, Button, Input, Radio, Spin, Typography } from './ui/host.js'
import { ArrowRightOutlined, EyeOutlined, EyeInvisibleOutlined } from './ui/icons.jsx'
import CaptchaGroup from './ui/captcha-group.jsx'
import useCaptchaVerification from './ui/use-captcha-verification.js'
import { turnstileErrorText } from './ui/turnstile-errors.js'
import { loginText } from './ui/login-i18n.js'
import { canRefreshVerification, mfaExpiresAt, loginServiceError } from './ui/login-state.js'
import styles from './ui/login.css'
export function createForm(host) {
  return function PlusLogin({ lang, busy, url }) {
    setHost({ ...host, url })
    const [sending, setSending] = useState(false)
    const logining = busy || sending, fetchingUser = false
    const pendingPassword = useRef('')
    const retryAfter = useRef(1)
    const captchaConsumed = useRef(false)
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
        const r = await fetch(url('/api/login'), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
        captchaConsumed.current = false
        if (r.status === 202) return await r.json()
        if (!r.ok) {
          const detail = await r.json().catch(() => ({}))
          captchaConsumed.current = detail?.captchaConsumed === true
          if (r.status === 429) {
            retryAfter.current = Math.max(1, Math.min(86400, Number(r.headers.get('Retry-After')) || 1))
            return 'tooManyAttempts'
          }
          if (r.status === 401) return detail?.error === 'mfa-expired' ? 'mfaExpired' : body.challengeId ? 'incorrectMfa' : 'incorrectPassword'
          if (r.status === 503) {
            if (detail?.error === 'server-busy') retryAfter.current = Math.max(1, Math.min(3600, Number(r.headers.get('Retry-After')) || 5))
            return loginServiceError(detail?.error)
          }
          return 'loginFailed'
        }
        pendingPassword.current = ''
        window.location.reload()
        return ''
      } catch { return 'loginFailed' }
    }
    const [passwordVisible, setPasswordVisible] = useState(false)
    const [error, setError] = useState('')
    const [captchaError, setCaptchaError] = useState('')
    const [captcha, setCaptcha] = useState(null)
    const [captchaAnswer, setCaptchaAnswer] = useState({})
    const [captchaLoading, setCaptchaLoading] = useState(false)
    const [captchaLoadFailed, setCaptchaLoadFailed] = useState(false)
    const [retryAt, setRetryAt] = useState(0)
    const [retrySeconds, setRetrySeconds] = useState(0)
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
    const mfaDeadline = useRef(0)

    const t = loginText(lang)
    const captchaProgress = useCaptchaVerification(captcha, captchaAnswer, setCaptchaAnswer, () => {}, () => refreshCaptcha(true), url)
    const canRefresh = canRefreshVerification({ loading: captchaLoading, busy: logining, retryAt, retrySeconds, loadFailed: captchaLoadFailed, failed: captchaProgress.failed, challenge: captcha })
    useEffect(() => {
      const tick = () => setRetrySeconds(Math.max(0, Math.ceil((retryAt - Date.now()) / 1000)))
      tick()
      if (!retryAt) return
      const timer = setInterval(tick, 250)
      return () => clearInterval(timer)
    }, [retryAt])
    const captchaReady = !!captcha && !captchaLoading && (!captchaEnabled || (!!captchaProgress.receipt && captchaProgress.expires > Date.now()))

    const refreshCaptcha = async (force = false) => {
      if (refreshing.current || Date.now() < retryAt || (force !== true && !canRefresh)) return
      refreshing.current = true
      setCaptchaLoading(true)
      setCaptchaError('')
      setCaptchaLoadFailed(false)
      setCaptcha(null)
      setCaptchaAnswer({})
      try {
        const response = await window.fetch(url('/api/login/challenge'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ browser: true, refresh: true })
        })
        const busy = response.status === 503 && (await response.clone().json().catch(() => null))?.error === 'server-busy'
        if (response.status === 429 || busy) {
          setRetryAt(Date.now() + Math.max(1, Math.min(3600, Number(response.headers.get('Retry-After')) || 60)) * 1000)
          setCaptchaError(busy ? 'serverBusy' : 'captchaRateLimited')
          setCaptchaLoadFailed(true)
          return
        }
        if (!response.ok) throw new Error('CAPTCHA')
        const data = await response.json()
        setCaptcha(data)
        setCaptchaAnswer({})
      } catch {
        setCaptchaLoadFailed(true)
        setCaptchaError('captchaUnavailable')
      } finally {
        refreshing.current = false
        setCaptchaLoading(false)
      }
    }

    useEffect(() => {
      refreshCaptcha(true)
    }, [])

    useEffect(() => {
      if (refreshAfterCooldown.current && !pending && !logining && !captchaLoading && retrySeconds === 0 && Date.now() >= retryAt) {
        refreshAfterCooldown.current = false
        refreshCaptcha(true)
      }
    }, [retrySeconds, retryAt, pending, logining, captchaLoading])

    const restart = (expired = false) => {
      pendingPassword.current = ''
      mfaDeadline.current = 0
      setPending(null)
      setMfaMethod('totp')
      setPasswordVisible(false)
      setEmailCode('')
      setTotpCode('')
      setError(expired === true ? 'mfaExpired' : '')
      if (Date.now() < retryAt) refreshAfterCooldown.current = true
      else refreshCaptcha(true)
    }

    useEffect(() => {
      if (!pending || logining) return
      const expire = () => restart(true)
      const timer = setTimeout(expire, Math.max(0, mfaDeadline.current - Date.now()))
      return () => clearTimeout(timer)
    }, [pending, logining, retryAt])

    const requestEmail = async () => {
      if (!alternative || !pending || submitting.current || Date.now() < retryAt) return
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
          if (result === 'tooManyAttempts') setRetryAt(Date.now() + (retryAfter.current || 1) * 1000)
        }
      } finally {
        submitting.current = false
        setSending(false)
      }
    }

    const handleSubmit = async () => {
      if (logining || fetchingUser || submitting.current || Date.now() < retryAt || (pending && !mfaReady)) return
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
          if (result === 'tooManyAttempts') setRetryAt(Date.now() + (retryAfter.current || 1) * 1000)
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
          if (!pending && ['incorrectPassword', 'incorrectCaptcha'].includes(result)) {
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
                    onError={(code) => {
                      setCaptchaLoadFailed(true)
                      setCaptchaError(turnstileErrorText(code, lang) || (typeof code === 'string' && /^tencent-10[0-9]{2}$/.test(code)) ? code : code === 'recaptcha-widget-error' ? code : 'captchaUnavailable')
                    }}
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
            <Typography.Text type="danger">{turnstileErrorText(captchaError, lang) || (captchaError === 'recaptcha-widget-error' ? (lang === 'zh' ? '谷歌组件加载失败，请核对 Checkbox 密钥及网络。' : 'Google widget failed. Check the Checkbox key and network.') : /^tencent-10[0-9]{2}$/.test(captchaError) ? (lang === 'zh' ? '腾讯验证码加载失败（' + captchaError.slice(8) + '），请刷新重试。' : 'Tencent verification failed (' + captchaError.slice(8) + '). Retry.') : t[captchaError])}</Typography.Text>
          </div>
        )}
      </div>
    )
  }
}
