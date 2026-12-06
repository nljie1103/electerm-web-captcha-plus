// Built as a browser ES module. React and the themed inputs come from the host.
export function createForm ({ React, Input, Button }) {
  const { useEffect, useRef, useState } = React
  return function VerificationForm ({ lang, text, busy, login, url }) {
    const t = { ...text, ...labels[lang] }
    const [password, setPassword] = useState('')
    const [captcha, setCaptcha] = useState(null)
    const [answer, setAnswer] = useState('')
    const [pending, setPending] = useState(null)
    const [emailCode, setEmailCode] = useState('')
    const [totpCode, setTotpCode] = useState('')
    const [error, setError] = useState('')
    const [loading, setLoading] = useState(true)
    const submitting = useRef(false)

    async function refresh () {
      setLoading(true)
      setCaptcha(null)
      setAnswer('')
      try {
        const res = await fetch(url('/api/login/challenge'), { method: 'POST' })
        if (!res.ok) throw new Error()
        const data = await res.json()
        setCaptcha(data)
        if (data.type === 'slider') setAnswer(0)
      } catch {
        setError('captchaUnavailable')
      } finally {
        setLoading(false)
      }
    }
    useEffect(() => { refresh() }, [])

    function restart () {
      setPending(null)
      setPassword('')
      setEmailCode('')
      setTotpCode('')
      setError('')
      refresh()
    }

    async function submit (event) {
      event.preventDefault()
      if (busy || submitting.current) return
      submitting.current = true
      setError('')
      try {
        const result = await login(pending
          ? { password, challengeId: pending.challengeId, emailCode, totpCode }
          : { password, captchaId: captcha?.id, captchaAnswer: answer })
        if (typeof result === 'object' && result?.challengeId) {
          setPending(result)
          setCaptcha(null)
          setAnswer('')
        } else if (result) {
          setError(result === 'incorrectPassword' ? 'incorrectVerification' : result)
          if (!pending && captcha?.type !== 'none') await refresh()
        }
      } finally {
        submitting.current = false
      }
    }

    const codeInput = (label, value, update) => (
      <Input
        aria-label={label} placeholder={label} value={value} inputMode='numeric'
        autoComplete='one-time-code' required pattern='[0-9]{6}' maxLength={6}
        onChange={e => update(e.target.value)}
      />
    )
    return (
      <form onSubmit={submit} style={{ display: 'grid', gap: 8, padding: 8 }}>
        {!pending && (
          <Input.Password
            aria-label={t.password} placeholder={t.password} value={password} autoComplete='current-password'
            required readOnly={busy} onChange={e => setPassword(e.target.value)}
          />
        )}
        {captcha?.type === 'image' && (
          <>
            <img style={{ maxWidth: '100%', justifySelf: 'center' }} src={captcha.image} alt={t.captchaLabel} />
            <Input aria-label={t.captchaLabel} placeholder={t.captchaLabel} value={answer} autoComplete='off' required maxLength={5} onChange={e => setAnswer(e.target.value)} />
          </>
        )}
        {captcha?.type === 'slider' && (
          <>
            <div style={{ position: 'relative', width: '100%', maxWidth: captcha.width, justifySelf: 'center' }}>
              <img src={captcha.image} alt='' style={{ display: 'block', width: '100%' }} />
              <img src={captcha.piece} alt='' style={{ position: 'absolute', left: (100 * answer / captcha.width) + '%', top: (100 * captcha.top / captcha.height) + '%', width: (100 * captcha.pieceWidth / captcha.width) + '%' }} />
            </div>
            <input type='range' aria-label={t.sliderLabel} min={0} max={captcha.width - captcha.pieceWidth} value={answer} onChange={e => setAnswer(Number(e.target.value))} />
          </>
        )}
        {!pending && captcha?.type !== 'none' && (
          <Button disabled={loading || busy} onClick={() => { setError(''); refresh() }}>{t.refreshCaptcha}</Button>
        )}
        {pending?.email && codeInput(t.emailCode, emailCode, setEmailCode)}
        {pending?.totp && codeInput(t.totpCode, totpCode, setTotpCode)}
        <Button htmlType='submit' type='primary' disabled={busy || (!pending && !captcha)}>{t.signIn}</Button>
        {pending && <Button disabled={busy} onClick={restart}>{t.backToLogin}</Button>}
        {error && <div role='alert'>{t[error]}</div>}
      </form>
    )
  }
}

const labels = {
  en: {
    captchaLabel: 'Enter the characters in the image',
    sliderLabel: 'Slide the puzzle piece into the gap',
    refreshCaptcha: 'Refresh verification',
    captchaUnavailable: 'Could not load verification. Refresh and try again.',
    emailCode: 'Email verification code',
    totpCode: 'Authenticator code',
    incorrectVerification: 'Incorrect or expired credentials or verification. Try again or restart sign-in.',
    backToLogin: 'Back to password sign-in'
  },
  zh: {
    captchaLabel: '请输入图片中的字符',
    sliderLabel: '滑动拼图至缺口',
    refreshCaptcha: '刷新验证码',
    captchaUnavailable: '验证码加载失败，请刷新重试。',
    emailCode: '邮箱验证码',
    totpCode: '身份验证器验证码',
    incorrectVerification: '凭据或验证码错误或过期，请重试或重新登录。',
    backToLogin: '返回密码登录'
  }
}
