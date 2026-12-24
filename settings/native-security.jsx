// The security console: owns the policy draft, the password shared by all
// sections and every request to the management API. Each section renders
// from ConsoleContext (settings/console/).
import React from 'react'
import { useState, useRef, useEffect } from 'react'
import { Alert, Button, Input, Select, Space, Tag, Modal, Spin } from 'antd'
import { Secret, TOTP } from 'otpauth'
import { hostnameAdminText } from './hostname-text.js'
import { emailFields, optionalFields, providerFields, providerProgress, requiresTotpConfirmation } from '../ui/security-form-fields.js'
import { ConsoleContext } from './console/context.js'
import { saveBlockMessages, saveBlockReason } from './console/save-rules.js'
import AuditSection from './console/sections/audit.jsx'
import AvailabilitySection from './console/sections/availability.jsx'
import CaptchaSection from './console/sections/captcha.jsx'
import HostnamesSection from './console/sections/hostnames.jsx'
import LimitsSection from './console/sections/limits.jsx'
import DeploymentSection from './console/sections/deployment.jsx'
import NetworkSection from './console/sections/network.jsx'
import SecondFactorSection from './console/sections/second-factor.jsx'
import { Glyph, sections, Overview } from './console-ui.jsx'
import { authorizeRepairCommand } from './repair-command.js'
import { totpEnrollment } from './totp-label.js'
import UpdatePanel from './update-panel.jsx'

export default function SecuritySettings({ lang }) {
  const [data, setData] = useState(null)
  const [activeSection, setActiveSection] = useState('overview')
  const [modal, modalContext] = Modal.useModal()
  const [password, setPassword] = useState('')
  const [recoveryProof, setRecoveryProof] = useState('')
  const [restoreRequirements, setRestoreRequirements] = useState(null)
  const [emailEnrollment, setEmailEnrollment] = useState(null)
  const [emailProof, setEmailProof] = useState('')
  const [chooseMfa, setChooseMfa] = useState(false)
  const [revealed, setRevealed] = useState(null)
  const [patch, setPatch] = useState({})
  const [totpProof, setTotpProof] = useState('')
  const [enrollmentSuffix, setEnrollmentSuffix] = useState('')
  const [showManualSecret, setShowManualSecret] = useState(false)
  const [recoveryCodes, setRecoveryCodes] = useState([])
  const [auditEntries, setAuditEntries] = useState(null)
  const [captchaTest, setCaptchaTest] = useState(null)
  const [testProvider, setTestProvider] = useState('')
  const [testMessage, setTestMessage] = useState(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(null)
  const pending = useRef(false)
  const revealEpoch = useRef(0)
  const hideRevealed = () => {
    revealEpoch.current += 1
    setRevealed(null)
  }
  const activeTest = useRef(null)
  const cancelTest = () => {
    const current = activeTest.current
    activeTest.current = null
    if (current) fetch('api/test/action', { method: 'POST', credentials: 'same-origin', cache: 'no-store', keepalive: true, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...current, action: 'cancel' }) }).catch(() => {})
  }
  const clearCaptchaTest = () => {
    cancelTest()
    setCaptchaTest(null)
  }
  const clearDraft = () => {
    setRestoreRequirements(null)
    setTestMessage(null)
    setEmailEnrollment(null)
    setEmailProof('')
    setChooseMfa(false)
    hideRevealed()
    setPatch({})
    setTotpProof('')
    setEnrollmentSuffix('')
    setShowManualSecret(false)
    clearCaptchaTest()
  }
  let enrollmentUri = '', enrollmentName = ''
  if (patch.TOTP_SECRET && enrollmentSuffix && patch.ENABLE_TOTP !== '0') {
    try {
      const secret = Secret.fromBase32(patch.TOTP_SECRET.toUpperCase())
      if (secret.buffer.byteLength >= 20) {
        const enrollment = totpEnrollment(secret, window.location.hostname, enrollmentSuffix)
        enrollmentUri = enrollment.uri
        enrollmentName = enrollment.name
      }
    } catch { /* Incomplete manual secret. */ }
  }
  const zh = lang === 'zh'
  const t = (en, cn) => zh ? cn : en
  const url = 'api'
  const confirmAction = (title, danger = false) => modal.confirm({ title, okText: t('Confirm', '确认'), cancelText: t('Cancel', '取消'), okButtonProps: { danger }, centered: true, maskClosable: false })
  const navigate = (id) => {
    if (busy || id === activeSection) return
    if (activeSection === 'captcha')clearCaptchaTest()
    hideRevealed()
    setActiveSection(id)
    window.scrollTo({ top: 0, behavior: 'instant' })
  }
  const currentSection = sections.find(([id]) => id === activeSection)
  // Adapt the exact Plus UI contract to existing protected extension endpoints.
  const request = (path, method = 'GET', body) => {
    const route = path.slice(url.length)
    if (method === 'GET') return fetch(path, { credentials: 'same-origin', cache: 'no-store' })
    let payload = { ...body }
    if (route === '/captcha-test/challenge') {
      path = url + '/test/start'
      payload.provider = payload.provider || ''
    } else {
      payload.password = password
      if (method === 'PUT' || route === '/restore') {
        path = url + '/save'
        payload = { ...payload, restore: route === '/restore', totpCode: body.totpProof, emailId: body.emailEnrollmentId, emailCode: body.emailProof }
      } else if (route === '/email-enrollment')path = url + '/email'
      else if (route === '/recovery-codes') {
        path = url + '/recovery'
        payload.totpCode = recoveryProof
      }
    }
    return fetch(path, { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
  }
  const applySnapshot = (snap) => {
    setData({ ...snap, policy: snap.settings, ipWhitelist: snap.ipStatus, tianaiService: snap.tianaiService })
  }
  const load = async () => {
    const response = await request(url)
    if (!response.ok) throw new Error('load')
    applySnapshot(await response.json())
  }
  const run = async (fn) => {
    if (pending.current) return
    pending.current = true
    setBusy(true)
    hideRevealed()
    setMessage(null)
    try {
      await fn()
    } catch {
      setMessage({ type: 'error', text: t('Request failed. Check the server and sign-in state.', '请求失败，请检查服务及登录状态。') })
    } finally {
      pending.current = false
      setBusy(false)
    }
  }
  // The upstream drawer only mounts this component on the active tab.
  // Leaving the tab discards unsaved drafts and one-time recovery codes.
  useEffect(() => {
    run(load)
    window.addEventListener('pagehide', cancelTest)
    return () => {
      window.removeEventListener('pagehide', cancelTest)
      cancelTest()
    }
  }, [])
  // Invalidate pending reveal requests as well as already displayed values.
  useEffect(() => {
    const hide = () => hideRevealed()
    const visibility = () => {
      if (document.hidden) hide()
    }
    window.addEventListener('blur', hide)
    window.addEventListener('pagehide', hide)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      revealEpoch.current += 1
      window.removeEventListener('blur', hide)
      window.removeEventListener('pagehide', hide)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [])
  useEffect(() => {
    if (!revealed) return
    const timer = setTimeout(hideRevealed, 30000)
    return () => clearTimeout(timer)
  }, [revealed])
  const update = (key, value) => {
    setMessage(previous => previous?.type === 'success' ? null : previous)
    if (key === 'ENABLE_EMAIL_2FA' || emailFields.some(([field]) => field === key)) {
      setEmailEnrollment(null)
      setEmailProof('')
    }
    hideRevealed()
    setPatch(previous => ({ ...previous, [key]: value }))
  }
  const policy = { ...data?.policy, ...patch }
  const whitelistEnabled = policy.ENABLE_IP_WHITELIST === '1'
  const whitelistEntries = (policy.IP_WHITELIST || '').split(',').filter(Boolean)
  const repairDomain = window.location.hostname
  const repairCommand = window.location.protocol === 'https:' ? authorizeRepairCommand({ host: data?.host, version: data?.extensionVersion, domain: repairDomain }) : ''
  const ipSourceReady = data?.ipWhitelist?.source !== 'disabled' && !!data?.ipWhitelist
  const selectedProviders = (policy.CAPTCHA_TYPE || 'none').split(',').filter(p => p !== 'none')
  const commercialTest = (testProvider ? [testProvider] : (data?.policy?.CAPTCHA_TYPE || 'none').split(',')).some(p => ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'].includes(p))
  const selectedTianai = (policy.TIANAI_TYPE ?? 'SLIDER').split(',').filter(Boolean)
  const invalidTianai = !selectedTianai.length
  const bothFactors = policy.ENABLE_EMAIL_2FA === '1' && policy.ENABLE_TOTP === '1'

  const mfaEnabled = chooseMfa || policy.ENABLE_EMAIL_2FA === '1' || policy.ENABLE_TOTP === '1'
  const needsEmailProof = policy.ENABLE_EMAIL_2FA === '1' && (data?.policy.ENABLE_EMAIL_2FA !== '1' || emailFields.some(([key, , , , secret]) => Object.hasOwn(patch, key) && (secret || patch[key] !== (data?.credentialStatus?.[key]?.value ?? ''))))
  const emailReady = !!emailEnrollment && /^[0-9]{6}$/.test(emailProof)
  const needsTotpProof = requiresTotpConfirmation(data?.policy, patch)
  const dirty = Object.keys(patch).length > 0
  const saveBlockId = saveBlockReason({
    data,
    dirty,
    restoreRequirements,
    whitelistEnabled,
    ipSourceReady,
    whitelistEntries,
    selectedProviders,
    invalidTianai,
    mfaEnabled,
    policy,
    needsEmailProof,
    emailReady,
    needsTotpProof,
    totpProof,
    patch,
    enrollmentUri
  })
  const saveBlock = saveBlockId ? t(...saveBlockMessages[saveBlockId]) : ''
  const canSave = !!data && dirty && !busy && !saveBlock
  const saveHint = saveBlock || (dirty && !password
    ? t('Enter your current login password below to save all changes.', '请在下方输入当前登录密码，即可一次保存所有修改。')
    : '')
  const resetField = (key) => {
    hideRevealed()
    if (key === 'TOTP_SECRET')setEnrollmentSuffix('')
    if (emailFields.some(([field]) => field === key)) {
      setEmailEnrollment(null)
      setEmailProof('')
    }
    setPatch((previous) => {
      const next = { ...previous }
      delete next[key]
      return next
    })
  }
  const renderField = ([key, en, cn, example, secret]) => {
    const edited = Object.hasOwn(patch, key)
    const info = data.credentialStatus?.[key]
    const stored = info?.configured ?? (secret ? !!data.configuredSecrets[key] : !!data.settings[key])
    const source = info?.source
    const visible = !edited && secret && revealed?.field === key ? revealed.value : null
    const label = t(en, cn) + (key === 'RECAPTCHA_MIN_SCORE' ? t(' (optional, default 0.5)', '（可选，默认 0.5）') : optionalFields.includes(key) ? t(' (optional)', '（可选）') : '')
    const InputComponent = secret ? Input.Password : Input
    return (
      <div key={key} className="plus-security-field">
        <label className="plus-security-label" htmlFor={'plus-' + key}>{label}</label>
        <InputComponent
          id={'plus-' + key}
          aria-label={label}
          disabled={busy}
          maxLength={4096}
          autoComplete={secret ? 'new-password' : 'off'}
          value={edited ? patch[key] : (secret ? '' : info?.value ?? data.settings[key] ?? '')}
          placeholder={secret && stored ? t('Configured; enter a new value to replace', '已配置，输入新密钥即可替换') : t('Enter ' + en + (example ? ' (' + example + ')' : ''), '请输入' + cn + (example ? '（' + example + '）' : ''))}
          onChange={(e) => {
            if (secret && !e.target.value) resetField(key)
            else update(key, e.target.value)
          }}
        />
        {visible !== null && <Input readOnly value={visible} aria-label={label + t(' (revealed)', '（已显示）')} autoComplete="off" />}
        <div className="plus-security-field-meta">
          <Tag color={edited ? 'orange' : stored ? 'green' : undefined}>{edited
            ? (patch[key] ? t('Pending save', '待保存') : key === 'RECAPTCHA_MIN_SCORE' ? t('Restore default 0.5 on save', '保存后恢复默认值 0.5') : t('Pending removal', '待清除'))
            : stored
              ? (source === 'default' ? t('Using default (0.5)', '使用默认值（0.5）') : source === 'environment' ? t('From environment', '启动环境已配置') : t('Saved', '已保存'))
              : t('Not configured', '未配置')}
          </Tag>
          {secret && stored && !edited && renderReveal(key)}
          {edited && <Button type="link" size="small" disabled={busy} onClick={() => resetField(key)}>{t('Undo', '撤销修改')}</Button>}
          {secret && stored && source !== 'environment' && !edited && (
            <Button
              type="link"
              size="small"
              danger
              disabled={busy}
              onClick={async () => {
                if (await confirmAction(t('Clear this saved secret on save?', '保存时清除此密钥？启用的服务可能无法使用。'), true)) update(key, '')
              }}
            >{t('Clear', '清除密钥')}
            </Button>
          )}
        </div>
      </div>
    )
  }
  const revealField = field => run(async () => {
    const epoch = revealEpoch.current
    const response = await request(url + '/reveal-field', 'POST', { revision: data.revision, field })
    if (!response.ok) {
      const detail = await response.json().catch(() => null)
      const errors = {
        'incorrect-password': t('Incorrect administrator password. Please try again.', '管理员密码不正确，请重新输入。'),
        'reauth-rate-limited': t('Too many authentication attempts. Try again in one minute.', '验证次数过多，请一分钟后重试。'),
        'revision-conflict': t('Settings changed. Reload and retry.', '配置版本已变化，请刷新后重试。'),
        'field-not-configured': t('This field is not configured.', '此字段未配置。')
      }
      setMessage({ type: 'error', text: errors[detail?.error] || t('Unable to view this field. Check your session.', '无法查看此字段，请检查登录状态。') })
      return
    }
    const result = await response.json()
    if (epoch === revealEpoch.current && !document.hidden && typeof result.value === 'string') {
      setRevealed({ field, value: result.value })
    }
  })
  const renderReveal = (key) => {
    const visible = revealed?.field === key
    return (
      <Space wrap size={4}>
        <Button
          size="small"
          type="link"
          aria-label={(visible ? t('Hide', '隐藏') : t('View', '查看')) + ' ' + key}
          disabled={busy || dirty || !password}
          title={t('Enter the current login password below. Hidden after 30 seconds or leaving the window.', '请在下方输入当前登录密码。30秒后或离开窗口自动隐藏。')}
          onClick={() => visible ? hideRevealed() : revealField(key)}
        >{visible ? t('Hide', '隐藏') : t('View', '查看')}
        </Button>
        {visible && (
          <Button
            size="small"
            type="link"
            aria-label={t('Copy', '复制') + ' ' + key}
            disabled={busy}
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(revealed.value)
                setMessage({ type: 'success', text: t('Copied. Clear your clipboard when finished.', '已复制，使用完毕后请清理剪贴板。') })
              } catch { setMessage({ type: 'warning', text: t('Clipboard unavailable. Select the visible value to copy manually.', '无法访问剪贴板，请选中显示的原值手动复制。') }) }
            }}
          >{t('Copy', '复制')}
          </Button>
        )}
      </Space>
    )
  }
  const providerTitle = ([id, en, cn]) => {
    const { total, filled } = providerProgress(id, data.credentialStatus, patch)
    return (
      <div className="plus-security-provider-title">
        <strong>{t(en, cn)}</strong>
        <Space wrap size={4}>
          <Tag color={selectedProviders.includes(id) ? 'blue' : undefined}>{selectedProviders.includes(id) ? t('Selected', '已选用') : t('Not selected', '未选用')}</Tag>
          <Tag color={filled === total ? 'green' : filled ? 'orange' : undefined}>{filled === total ? t('Fields complete (not tested)', '字段齐全（未验证）') : filled ? t('Incomplete', '配置不完整') : t('Not configured', '未配置')} · {filled}/{total}</Tag>
        </Space>
      </div>
    )
  }
  const renderProvider = (id) => {
    const fields = providerFields[id]
    return (
      <div className="plus-security-provider-fields">
        {id === 'tencent'
          ? (
              <>
                <div className="plus-security-field">
                  <label htmlFor="plus-tencent-region">{t('Tencent Cloud account region', '腾讯云账号所属站点')}</label>
                  <Select
                    id="plus-tencent-region"
                    aria-label={t('Tencent Cloud account region', '腾讯云账号所属站点')}
                    disabled={busy}
                    value={patch.TENCENT_REGION ?? data.credentialStatus?.TENCENT_REGION?.value ?? 'cn'}
                    onChange={value => update('TENCENT_REGION', value)}
                    options={[
                      { value: 'cn', label: t('China mainland (cloud.tencent.com)', '中国站（cloud.tencent.com）') },
                      { value: 'intl', label: t('International (tencentcloud.com)', '国际站（tencentcloud.com）') }
                    ]}
                  />
                  <span className="plus-security-muted">{t('Match your account console. Save before testing. Refresh this page if changing regions after loading a Tencent widget.', '必须与申请验证码的账号站点一致。先保存再测试；若已加载腾讯组件后切换站点，请刷新页面。')}</span>
                </div>
                <h4>{t('CAPTCHA console credentials', '一、验证码控制台凭据')}</h4>
                <div className="plus-security-grid">{fields.slice(0, 2).map(renderField)}</div>
                <h4>{t('Tencent Cloud API credentials (CAM)', '二、腾讯云 API 凭据（访问管理）')}</h4>
                <p className="plus-security-muted">{t('The official server-side ticket API also requires a signed request. Use a dedicated least-privilege CAM key.', '腾讯云官方服务端票据核查接口还需 API 签名。请使用仅授权验证码核查的专用子账号密钥。')}</p>
                <div className="plus-security-grid">{fields.slice(2).map(renderField)}</div>
                <a href={(patch.TENCENT_REGION ?? data.credentialStatus?.TENCENT_REGION?.value) === 'intl' ? 'https://console.tencentcloud.com/cam/capi' : 'https://console.cloud.tencent.com/cam/capi'} target="_blank" rel="noreferrer">{t('Open CAM API key management', '前往腾讯云 API 密钥管理')}</a>
              </>
            )
          : <div className="plus-security-grid">{fields.map(renderField)}</div>}
      </div>
    )
  }
  const write = (restore) => {
    if (!restore && !canSave) return
    if (!password) {
      document.getElementById('global-admin-password')?.focus()
      return
    }
    return run(async () => {
      if (restore && !restoreRequirements) {
        const check = await request(url + '/check', 'POST', { revision: data.revision, restore: true })
        if (!check.ok) {
          setMessage({ type: 'error', text: t('Cannot check previous settings. Verify your current password and revision.', '无法检查历史配置，请核对当前密码和配置版本。') })
          return
        }
        const requirements = await check.json()
        if (requirements.emailConfirmation || requirements.totpConfirmation) {
          clearDraft()
          setRestoreRequirements(requirements)
          return
        }
      }
      // Keep server-side verification mandatory. When a new local QR secret is
      // present, catch obvious typing errors before submitting the configuration.
      if (!restore && needsTotpProof && enrollmentUri) {
        const authenticator = new TOTP({ secret: Secret.fromBase32(patch.TOTP_SECRET.toUpperCase()), algorithm: 'SHA1', digits: 6, period: 30 })
        if (authenticator.validate({ token: totpProof, window: 1 }) === null) {
          setMessage({ type: 'error', text: t('The code does not match. Enter the current six-digit code and try again.', '验证码不匹配，请输入身份验证器当前的六位验证码后重试。') })
          return
        }
      }
      setRecoveryCodes([])
      const response = await request(restore ? url + '/restore' : url, restore ? 'POST' : 'PUT', restore
        ? { revision: data.revision, totpProof, emailEnrollmentId: emailEnrollment?.id, emailProof }
        : {
            revision: data.revision,
            patch,
            ...(totpProof ? { totpProof } : {}),
            ...(needsEmailProof ? { emailEnrollmentId: emailEnrollment.id, emailProof } : {})
          })
      if (!response.ok) {
        const messages = {
          400: t('Invalid configuration. Check the fields and retry.', '配置不合法，请检查字段后重试。'),
          401: t('Sign in again.', '请重新登录。'),
          403: t('Request denied. Check the access origin and authentication configuration.', '请求被拒绝，请检查访问域名及认证配置。'),
          409: t('Settings changed or no history is available. Reload settings.', '配置版本冲突或没有历史记录，请刷新配置。')
        }
        const detail = await response.json().catch(() => null)
        setMessage({
          type: 'error',
          text: detail?.error === 'incorrect-password'
            ? t('Incorrect administrator password. Please try again.', '管理员密码不正确，请重新输入。')
            : detail?.error === 'reauth-rate-limited'
              ? t('Too many authentication attempts. Try again in one minute.', '验证次数过多，请一分钟后重试。')
              : detail?.error === 'invalid-ip-whitelist'
                ? t('Invalid IP whitelist or missing trusted IP source. Check the addresses and server configuration.', 'IP 白名单地址或网段不合法，或服务器未配置可信 IP 来源，请检查后重试。')
                : detail?.error === 'invalid-rate-limit'
                  ? t('Invalid rate limit: ', '限流设置不合法：') + (detail.field || '') + t('. Check its range and that per-second limits do not exceed per-minute limits.', '。请检查取值范围，且每秒限制不得大于每分钟限制。')
                  : detail?.error === 'tianai-not-configured'
                    ? t('Tianai runtime unavailable. Check the built-in runtime or external service.', '天爱运行环境不可用，请检查内置组件或外部服务。')
                    : detail?.error === 'tianai-not-supported-here'
                      ? t('Built-in Tianai is not supported in this location (see Tianai runtime below). Choose another CAPTCHA, or move Electerm Web outside the BaoTa-managed directory.', '内置天爱不支持当前位置（见下方“天爱运行时”）。请选择其他验证码，或将 Electerm Web 移到宝塔管理目录之外。')
                      : ['email-proof-required', 'email-confirmation-required'].includes(detail?.error)
                          ? t('Email verification is required or invalid. Check the code or resend. Restore cannot activate unverified email.', '邮箱验证码错误、过期或配置已改变，请重新发码验证。恢复旧版不能直接启用未经验证的邮箱。')
                          : detail?.error === 'totp-confirmation-required' ? t('Authenticator confirmation required. Check the six-digit code.', '需要验证身份验证器，请检查六位动态码。') : messages[response.status] || t('Save failed.', '保存失败。')
        })
        return
      }
      // Use the authoritative committed revision returned by the save endpoint.
      applySnapshot(await response.json())
      clearDraft()
      setPassword('')
      setRecoveryProof('')
      setMessage({ type: 'success', text: t('Saved and active. The next login uses the new policy.', '保存成功，配置已生效，下次登录立即使用新验证策略。') })
    })
  }
  const sendBindingCode = () => run(async () => {
    const mailPatch = Object.fromEntries(emailFields.filter(([key]) => Object.hasOwn(patch, key)).map(([key]) => [key, patch[key]]))
    const response = await request(url + '/email-enrollment', 'POST', { revision: data.revision, patch: mailPatch, ...(restoreRequirements ? { restore: true } : {}) })
    if (!response.ok) {
      const detail = await response.json().catch(() => null)
      const errors = {
        'smtp-refused': t('SMTP port refused the TCP connection. Check the server or hosting network restrictions.', 'SMTP 端口拒绝 TCP 连接，请检查邮件服务器或云电脑出站限制。'),
        'smtp-connection': t('SMTP connection failed before authentication.', 'SMTP 网络连接失败，尚未完成邮件认证。'),
        'smtp-auth': t('SMTP authentication failed.', 'SMTP 账号或授权码认证失败。'),
        'smtp-dns': t('SMTP hostname lookup failed.', 'SMTP 服务器域名解析失败。'),
        'smtp-timeout': t('SMTP connection timed out.', 'SMTP 连接超时，请检查网络。'),
        'smtp-tls': t('SMTP TLS negotiation failed.', 'SMTP TLS 握手失败，请检查端口和证书。'),
        'smtp-config': t('Incomplete or invalid SMTP configuration.', 'SMTP 配置不完整或格式错误。'),
        'smtp-rejected': t('SMTP server rejected the message.', '邮件服务器拒绝发送或收件人。')
      }
      setMessage({ type: 'error', text: response.status === 429 ? t('Please wait 60 seconds before resending.', '请等待60秒后重新发送。') : errors[detail?.error] || t('Email delivery failed. Check SMTP and recipient configuration.', '验证码邮件发送失败，请检查 SMTP 配置及收件邮箱。') })
      return
    }
    setEmailEnrollment(await response.json())
    setEmailProof('')
    setMessage({ type: 'success', text: t('Code sent. Check your inbox and enter the six-digit code within five minutes.', '验证码已发送，请在5分钟内输入邮件中的六位验证码并确认绑定。') })
  })
  const showAudit = () => run(async () => {
    const response = await request(url + '/audit?limit=50')
    if (!response.ok) throw new Error('audit')
    setAuditEntries((await response.json()).entries)
  })
  const captchaTestFailure = async (response, verifying = false) => {
    const detail = await response.json().catch(() => null)
    const seconds = Math.max(1, Math.min(60, Number(detail?.retryAfter || response.headers.get('Retry-After')) || 2))
    const errors = {
      'test-rate-limited': t('Testing too quickly. Retry in ' + seconds + ' seconds.', '测试过于频繁，请等待 ' + seconds + ' 秒再试。'),
      'test-config-missing': t('Missing required settings: ', '缺少必填配置：') + (Array.isArray(detail?.fields)
        ? detail.fields.map((key) => {
            const field = Object.values(providerFields).flat().find(([id]) => id === key)
            return field ? t(field[1], field[2]) : key === 'TIANAI_TOKEN' ? t('Tianai shared service key', '天爱服务共享密钥') : ''
          }).filter(Boolean).join('、')
        : ''),
      'test-config-invalid': t('Saved provider configuration has an invalid format. Check the provider fields.', '已保存的平台配置格式不合法，请检查对应字段。'),
      'test-no-provider': t('Choose a CAPTCHA provider to test.', '请先选择一个要测试的验证码平台。'),
      'test-revision-conflict': t('Settings have changed. Refresh the settings and retry.', '配置版本已变化，请刷新配置后重新测试。'),
      'test-expired': t('Test challenge expired or was already used. Start a new test.', '测试验证码已过期或已使用，请重新测试。'),
      'test-storage-unavailable': t('Unable to read saved security settings.', '服务端无法读取已保存的安全配置。'),
      'test-provider-unavailable': t('The server could not initialize or contact the CAPTCHA provider.', '服务端无法初始化或连接验证码平台。'),
      'hostname-not-authorized': t(...hostnameAdminText),
      'test-proof-rejected': t('Server verification failed. Check the challenge, keys, domain and network.', '服务端核验失败，请检查验证码、密钥、域名和网络。')
    }
    const fallback = response.status === 429
      ? errors['test-rate-limited']
      : response.status === 401
        ? t('Your administrator session is no longer valid.', '管理员登录会话已失效，请正常登录。')
        : response.status === 403
          ? t('Request denied. Check the access origin.', '请求被拒绝，请检查访问域名。')
          : response.status === 409
            ? errors['test-revision-conflict']
            : response.status === 503
              ? errors['test-provider-unavailable']
              : t('CAPTCHA test request failed (HTTP ' + response.status + ').', '验证码测试请求失败（HTTP ' + response.status + '）。')
    setTestMessage({ type: 'error', text: errors[detail?.error] || (verifying && response.status === 401 ? errors['test-proof-rejected'] : fallback) })
  }
  const beginCaptchaTest = () => run(async () => {
    clearCaptchaTest()
    setTestMessage(null)
    if (commercialTest) {
      setPassword('')
      setRecoveryProof('')
      setRecoveryCodes([])
    }
    const current = { revision: data.revision, requestId: Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('') }
    activeTest.current = current
    try {
      const response = await request(url + '/captcha-test/challenge', 'POST', { ...current, ...(testProvider ? { provider: testProvider } : {}) })
      if (activeTest.current !== current) return
      if (!response.ok) {
        cancelTest()
        return captchaTestFailure(response)
      }
      const challenge = await response.json()
      if (activeTest.current !== current) return
      setCaptchaTest({ ...challenge, ...current, isolated: (challenge.challenges || [challenge]).some(part => ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'].includes(part.type)) })
    } catch {
      if (activeTest.current === current) {
        cancelTest()
        setTestMessage({ type: 'error', text: t('Test request failed. Check the connection.', '测试请求失败，请检查网络连接。') })
      }
    }
  })
  const testMail = () => run(async () => {
    if (!await confirmAction(t('Send a test message to the saved recipient?', '向已保存的收件地址发送测试邮件？'))) return
    const response = await request(url + '/smtp-test', 'POST', { revision: data.revision })
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}))
      setMessage({ type: 'error', text: t('SMTP test failed: ', 'SMTP 测试失败：') + (detail.error || response.status) })
      return
    }
    const result = await response.json()
    setMessage(result.auditRecorded === false
      ? { type: 'warning', text: t('SMTP accepted the message, but recording the audit outcome failed. Check server storage.', 'SMTP 已接受邮件，但审计结果保存失败，请检查服务端存储。') }
      : { type: 'success', text: t('SMTP accepted the message. Confirm delivery in your inbox.', 'SMTP 已接受邮件，请确认实际收到。') })
  })
  const generateRecovery = () => run(async () => {
    if (!await confirmAction(t('Replace all recovery codes? Existing codes stop working.', '生成新恢复码？现有恢复码将立即失效。'), true)) return
    setRecoveryCodes([])
    const response = await request(url + '/recovery-codes', 'POST', { revision: data.revision })
    if (!response.ok) {
      setMessage({ type: 'error', text: t('Requires active TOTP and a valid session.', '需要已生效的 TOTP 和有效登录会话。') })
      return
    }
    setRecoveryCodes((await response.json()).codes)
    await load()
  })
  // Everything the sections in settings/console/sections/ read or call.
  const consoleState = {
    activeSection,
    auditEntries,
    beginCaptchaTest,
    bothFactors,
    busy,
    canSave,
    captchaTest,
    clearCaptchaTest,
    clearDraft,
    commercialTest,
    confirmAction,
    data,
    dirty,
    emailEnrollment,
    emailProof,
    emailReady,
    enrollmentName,
    enrollmentUri,
    generateRecovery,
    hideRevealed,
    invalidTianai,
    ipSourceReady,
    lang,
    load,
    mfaEnabled,
    needsEmailProof,
    needsTotpProof,
    password,
    patch,
    policy,
    providerTitle,
    recoveryCodes,
    recoveryProof,
    renderField,
    renderProvider,
    renderReveal,
    repairCommand,
    resetField,
    restoreRequirements,
    revealed,
    selectedProviders,
    selectedTianai,
    sendBindingCode,
    setChooseMfa,
    setEmailProof,
    setEnrollmentSuffix,
    setPassword,
    setPatch,
    setRecoveryProof,
    setShowManualSecret,
    setTestMessage,
    setTestProvider,
    setTotpProof,
    showAudit,
    showManualSecret,
    t,
    testMail,
    testMessage,
    testProvider,
    totpProof,
    update,
    whitelistEnabled,
    whitelistEntries,
    write
  }
  return (
    <ConsoleContext.Provider value={consoleState}>
      <div className="setting-tabs-login-security console-layout">
        {modalContext}
        <aside className="console-sidebar">
          <div className="console-nav-label">{t('WORKSPACE', '安全控制台')}</div>
          <nav aria-label={t('Settings navigation', '设置导航')}>
            {sections.map(([id, en, cn]) => <button key={id} type="button" className={'console-nav-item ' + (activeSection === id ? 'active' : '')} aria-current={activeSection === id ? 'page' : undefined} disabled={busy} onClick={() => navigate(id)}><Glyph name={id} /><span>{t(en, cn)}</span></button>)}
          </nav>
          <div className="console-sidebar-note"><span className="console-sidebar-dot" /><div><strong>{t('Independent extension', '独立登录扩展')}</strong><small>Electerm Web · CAPTCHA Plus</small></div></div>
        </aside>
        <main className="setting-row plus-security-native-content">
          <div className="plus-security-page">
            <div className="plus-security-header">
              <div>
                <div className="console-breadcrumb">{t('Settings', '设置')} / {t(currentSection[1], currentSection[2])}</div>
                <h2>{activeSection === 'overview' ? t('Login security', '登录安全') : t(currentSection[1], currentSection[2])}</h2>
                <div className="plus-security-muted">{activeSection === 'overview' ? t('Manage login verification and account protection.', '管理登录验证方式与账户安全保护。') : t(currentSection[3], currentSection[4])}</div>
              </div>
              <Space wrap>
                {data && <Tag color={data.restartRequired ? 'orange' : 'green'}>{data.restartRequired ? t('Restart required', '等待重启') : t('Settings active', '配置已生效')}</Tag>}
                <Button
                  icon={<Glyph name="refresh" size={16} />}
                  disabled={busy}
                  onClick={async () => {
                    if (dirty && !await confirmAction(t('Discard unsaved changes and reload?', '放弃未保存的修改并刷新？'), true)) return
                    clearDraft()
                    run(load)
                  }}
                >{t('Reload', '刷新')}
                </Button>
              </Space>
            </div>
            {busy && !data && <div className="console-loading" role="status"><Spin /> {t('Loading security settings…', '正在加载安全设置…')}</div>}
            {data && (
              <>
                {activeSection === 'update' && (
                  <UpdatePanel
                    lang={lang}
                    disabled={busy || dirty}
                    password={password}
                    onPasswordRequired={() => document.getElementById('global-admin-password')?.focus()}
                    onAccepted={() => {
                      setPassword('')
                      hideRevealed()
                    }}
                  />
                )}
                {activeSection === 'overview' && <><Overview data={data} t={t} navigate={navigate} /><Alert className="console-guidance" type="info" showIcon message={t('Changes apply to the next login immediately.', '保存后立即生效，下次登录采用新验证策略。')} description={t('Sensitive changes require the administrator password. New email and authenticator bindings require proof. Keep host recovery access.', '敏感操作需要当前管理员密码，新增邮箱及身份验证器绑定须验证。请保留主机恢复权限。')} /></>}

                <NetworkSection />
                <LimitsSection />
                <CaptchaSection />
                <HostnamesSection />
                <AvailabilitySection />
                <SecondFactorSection />
                <DeploymentSection />
                <AuditSection />
              </>
            )}
            <div className="plus-security-footer">
              {data && (
                <div className="console-global-auth">
                  <label htmlFor="global-admin-password"><Glyph name="key" size={16} /><span>{t('Current Electerm password', '当前 Electerm 登录密码')}</span></label>
                  <Input.Password
                    id="global-admin-password"
                    aria-label={t('Current Electerm password', '当前 Electerm 登录密码')}
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => {
                      hideRevealed()
                      setPassword(e.target.value)
                    }}
                    disabled={busy}
                    onPressEnter={() => { if (canSave && password)write(false) }}
                    placeholder={t('Enter once for all sections', '输入一次，适用于所有栏目')}
                  />
                  <span className="plus-security-muted">{t('Shared by all sections for saving and viewing hidden fields. After saving, enter the password again or press Save to focus this field; no page reload is required. Revealed values expire after 30 seconds.', '所有栏目共用此密码，可一次保存全部草稿或查看隐藏字段；保存后清空密码；再次保存时点击保存即可定位密码框，无需刷新页面。显示值30秒后隐藏。')}</span>
                </div>
              )}
              {saveHint && <div className="console-save-reason" role="status">{saveHint}</div>}
              {message && <Alert type={message.type} showIcon message={message.text} />}
              <div className="plus-security-footer-row">
                <span className="plus-security-muted"><span className={'console-dirty-dot ' + (dirty ? 'dirty' : '')} />{dirty ? t('Unsaved changes · ' + Object.keys(patch).length, '有未保存的修改 · ' + Object.keys(patch).length) : t('No unsaved changes', '暂无未保存修改')}</span>
                <Space wrap>
                  <Button disabled={busy || !dirty} onClick={async () => { if (await confirmAction(t('Discard unsaved changes?', '放弃未保存的修改？'), true))clearDraft() }}>{t('Discard changes', '放弃修改')}</Button>
                  <Button type="primary" loading={busy} disabled={!canSave} onClick={() => write(false)}>{t('Save settings', '保存设置')}</Button>
                </Space>
              </div>
            </div>
          </div>
        </main>
      </div>
    </ConsoleContext.Provider>
  )
}
