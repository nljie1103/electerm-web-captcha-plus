// The security console: owns the policy draft and every request to the
// management API. Each section renders from ConsoleContext
// (settings/console/). It opens only in an authorized Electerm session
// (settings/console/gate.jsx); after that no operation asks for a password
// again, except once before a stored secret is shown or the host does work.
import React from 'react'
import { useMemo, useState, useRef, useEffect } from 'react'
import { Alert, Button, Input, Select, Space, Tag, Modal, Spin } from 'antd'
import { Secret, TOTP } from 'otpauth'
import { hostnameAdminText } from './hostname-text.js'
import { emailFields, optionalFields, providerFields, providerProgress, requiresTotpConfirmation } from '../ui/security-form-fields.js'
import { createClient } from './console/client.js'
import { ConsoleContext } from './console/context.js'
import { ConsoleGate, PasswordDialog, SessionEnded } from './console/gate.jsx'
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
import { useHostJob } from './host-job.js'
import { authorizeRepairCommand } from './repair-command.js'
import { policyChanges, sessionFields, weakening } from './policy-changes.js'
import { RepairNotice } from './repair-result.jsx'
import { smtpFields } from './schema.js'
import { totpEnrollment } from './totp-label.js'
import UpdatePanel from './update-panel.jsx'

export default function SecuritySettings({ lang }) {
  // null until the server has said what this session may do.
  const [access, setAccess] = useState(null)
  // null, or why the session ended: 'session', 'policy' for a stricter one that
  // was saved here, or the host task it ended for.
  const [ended, setEnded] = useState(null)
  const hostTask = useRef(() => null)
  const endSession = () => setEnded(previous => previous || hostTask.current() || 'session')
  // The password dialog's answer, while it is open.
  const [asking, setAsking] = useState(null)
  const [data, setData] = useState(null)
  const [activeSection, setActiveSection] = useState('overview')
  const [modal, modalContext] = Modal.useModal()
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
  const [testWindow, setTestWindow] = useState(false)
  const [mailRecipient, setMailRecipient] = useState(null)
  const [mailResult, setMailResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState(null)
  const pending = useRef(false)
  const call = useMemo(() => createClient({
    onSessionEnd: endSession,
    onGate: () => setAccess({ passwordRequired: true, passwordVerified: false }),
    askPassword: () => new Promise(resolve => setAsking(() => resolve))
  }), [])
  const answer = (verified) => {
    asking?.(verified)
    setAsking(null)
  }
  const hostJob = useHostJob({ call, open: !!data && !ended, watching: ['network', 'update'].includes(activeSection) })
  hostTask.current = hostJob.restarting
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
    setTestWindow(false)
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
    if (method === 'GET') return call(path)
    let payload = { ...body }
    if (route === '/captcha-test/challenge') {
      path = url + '/test/start'
      payload.provider = payload.provider || ''
    } else if (method === 'PUT' || route === '/restore') {
      path = url + '/save'
      payload = { ...payload, restore: route === '/restore', totpCode: body.totpProof, emailId: body.emailEnrollmentId, emailCode: body.emailProof }
    } else if (route === '/email-enrollment') {
      path = url + '/email'
      payload.lang = lang
    } else if (route === '/recovery-codes') {
      path = url + '/recovery'
      payload.totpCode = recoveryProof
    }
    return call(path, { method: 'POST', body: payload })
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
  // What this session may do comes first; the settings only follow once the
  // server lets this session have them.
  const enter = async () => {
    const response = await call(url + '/session')
    if (!response.ok) {
      if (response.status !== 401) throw new Error('session')
      return
    }
    const next = await response.json()
    setAccess(next)
    if (!next.passwordRequired || next.passwordVerified) await load()
  }
  // Leaving the page discards unsaved drafts and one-time recovery codes.
  useEffect(() => {
    run(enter)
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
        'password-verification-required': t('Not shown: the password was not verified.', '未显示：尚未验证密码。'),
        'operation-rate-limited': t('Too many operations. Try again in one minute.', '操作过于频繁，请一分钟后重试。'),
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
          disabled={busy || dirty}
          title={t('Hidden after 30 seconds or when you leave the window. Save or discard changes first.', '30秒后或离开窗口自动隐藏。请先保存或放弃修改。')}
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
  const saveErrors = (response, detail) => {
    const errors = {
      'invalid-ip-whitelist': t('Invalid IP whitelist or missing trusted IP source. Check the addresses and server configuration.', 'IP 白名单地址或网段不合法，或服务器未配置可信 IP 来源，请检查后重试。'),
      'invalid-rate-limit': t('Invalid rate limit: ', '限流设置不合法：') + (detail?.field || '') + t('. Check its range and that per-second limits do not exceed per-minute limits.', '。请检查取值范围，且每秒限制不得大于每分钟限制。'),
      'out-of-range': t('Out of range: ', '数值超出范围：') + fieldName(detail?.field),
      'smtp-invalid': t('Check this mail setting: ', '邮件设置格式不正确：') + fieldName(detail?.field),
      'tianai-not-configured': t('Tianai runtime unavailable. Check the built-in runtime or external service.', '天爱运行环境不可用，请检查内置组件或外部服务。'),
      'tianai-not-supported-here': t('The built-in Tianai cannot be used in this deployment directory (see Tianai runtime below). Choose another CAPTCHA; the others are not affected.', '当前部署目录无法使用内置天爱（见下方“天爱运行时”）。请选择其他验证码，其他验证码不受此限制。'),
      'email-confirmation-required': t('Email verification is required or invalid. Check the code or resend. The previous sign-in policy stays in force.', '邮箱验证码错误、过期或配置已改变，请重新发码验证。原有登录策略保持不变。'),
      'totp-confirmation-required': t('Authenticator confirmation required. Check the six-digit code. The previous sign-in policy stays in force.', '需要验证身份验证器，请检查六位动态码。原有登录策略保持不变。'),
      'password-verification-required': t('Not saved. The stored SMTP password would be sent to a new server: enter it again, or verify your Electerm password.', '未保存。已存储的 SMTP 密码将发送到新的服务器：请重新填写 SMTP 密码，或验证 Electerm 登录密码。'),
      'operation-rate-limited': t('Too many operations. Try again in one minute.', '操作过于频繁，请一分钟后重试。'),
      'invalid-or-unavailable-configuration': t('Configuration validation failed. Check the fields of the providers in use.', '配置校验未通过，请检查已选用平台的字段。')
    }
    const byStatus = {
      400: t('Invalid configuration. Check the fields and retry.', '配置不合法，请检查字段后重试。'),
      401: t('Sign in again.', '请重新登录。'),
      403: t('Request denied. Check the access origin and authentication configuration.', '请求被拒绝，请检查访问域名及认证配置。'),
      409: t('Settings changed or no history is available. Reload settings.', '配置版本冲突或没有历史记录，请刷新配置。')
    }
    return errors[detail?.error] || byStatus[response.status] || t('Save failed.', '保存失败。')
  }
  // What lowers protection, and which signed-in browsers a change would end, is
  // confirmed once, before it is saved. The server counts the sessions.
  const confirmSave = async (changed, { restore = false, sessions = null } = {}) => {
    const list = restore ? [] : policyChanges(data.policy, { ...data.policy, ...changed }).filter(change => weakening[change])
    if (!restore && sessionFields.some(key => Object.hasOwn(changed, key))) {
      const check = await request(url + '/check', 'POST', { revision: data.revision, patch: changed })
      // A refused check is explained by the save itself.
      if (check.ok) sessions = (await check.json()).sessions
    }
    const ending = sessions?.end || 0
    if (!list.length && !ending) return true
    return modal.confirm({
      title: list.length ? t('These changes lower the protection of your sign-in', '以下修改会降低登录防护') : t('This change ends existing sign-ins', '此修改会结束已有的登录'),
      content: (
        <>
          {list.length > 0 && <ul className="console-confirm-list">{list.map(change => <li key={change}>{t(...weakening[change])}</li>)}</ul>}
          {ending > 0 && (
            <p data-sessions-ending={ending}>
              {t(ending + ' signed-in browser(s) do not meet the new requirements and will be signed out; their terminals close.', '有 ' + ending + ' 个已登录的浏览器不符合新要求，保存后将退出登录，其终端连接也会关闭。')}
              {sessions.own && ' ' + t('This browser is one of them: you will sign in again with the new requirements.', '其中包括当前浏览器：保存后需要按新要求重新登录。')}
            </p>
          )}
        </>
      ),
      okText: list.length ? t('Save anyway', '仍然保存') : t('Save and sign out', '保存并退出这些登录'),
      cancelText: t('Cancel', '取消'),
      okButtonProps: { danger: true },
      centered: true,
      maskClosable: false
    })
  }
  const savedText = ({ ended = 0, failed = 0 } = {}) => [
    t('Saved and active. The next login uses the new policy.', '保存成功，配置已生效，下次登录立即使用新验证策略。'),
    ended > 0 && t(ended + ' signed-in browser(s) that did not meet it were signed out.', '已退出 ' + ended + ' 个不符合新要求的登录。'),
    failed > 0 && t(failed + ' signed-in browser(s) could not be signed out yet; this is being retried. To end them at once, restart Electerm Web.', '有 ' + failed + ' 个登录暂未能退出，正在重试；如需立即结束，请重启 Electerm Web。')
  ].filter(Boolean).join(zh ? '' : ' ')
  // One request, one revision. The answer is the committed state.
  const commit = async (body, restore = false) => {
    setRecoveryCodes([])
    const response = await request(restore ? url + '/restore' : url, restore ? 'POST' : 'PUT', { revision: data.revision, ...body })
    if (!response.ok) {
      setMessage({ type: 'error', text: saveErrors(response, await response.json().catch(() => null)) })
      return false
    }
    const before = data.policy.ENABLE_CONSOLE_PASSWORD
    const snap = await response.json()
    if (snap.sessions?.own) setEnded('policy')
    applySnapshot(snap)
    setMessage({ type: snap.sessions?.failed ? 'warning' : 'success', text: savedText(snap.sessions) })
    // The server ends every console session that has not given the password
    // when this is switched on, this one included.
    if (before === '0' && snap.settings.ENABLE_CONSOLE_PASSWORD !== '0') setAccess({ passwordRequired: true, passwordVerified: false })
    return true
  }
  const write = (restore) => {
    if (!restore && !canSave) return
    return run(async () => {
      if (restore && !restoreRequirements) {
        const check = await request(url + '/check', 'POST', { revision: data.revision, restore: true })
        if (!check.ok) {
          setMessage({ type: 'error', text: t('Cannot check previous settings. Reload and retry.', '无法检查历史配置，请刷新后重试。') })
          return
        }
        const requirements = await check.json()
        if (requirements.emailConfirmation || requirements.totpConfirmation) {
          clearDraft()
          setRestoreRequirements(requirements)
          return
        }
        if (!await confirmSave({}, { restore: true, sessions: requirements.sessions })) return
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
      if (restore ? restoreRequirements && !await confirmSave({}, { restore: true, sessions: restoreRequirements.sessions }) : !await confirmSave(patch)) return
      const saved = await commit(restore
        ? { totpProof: totpProof || undefined, emailEnrollmentId: emailEnrollment?.id, emailProof: emailProof || undefined }
        : {
            patch,
            ...(totpProof ? { totpProof } : {}),
            ...(needsEmailProof ? { emailEnrollmentId: emailEnrollment.id, emailProof } : {})
          }, restore)
      if (!saved) return
      clearDraft()
      setRecoveryProof('')
    })
  }
  // One group of the page on its own: the rest of the draft stays a draft.
  const writeGroup = (keys, { withEmailProof = false } = {}) => run(async () => {
    const part = Object.fromEntries(keys.filter(key => Object.hasOwn(patch, key)).map(key => [key, patch[key]]))
    if (!Object.keys(part).length || !await confirmSave(part)) return
    if (!await commit({ patch: part, ...(withEmailProof ? { emailEnrollmentId: emailEnrollment?.id, emailProof } : {}) })) return
    setPatch(previous => Object.fromEntries(Object.entries(previous).filter(([key]) => !Object.hasOwn(part, key))))
    // The server forgets a code sent for the previous revision.
    setEmailEnrollment(null)
    setEmailProof('')
  })
  const fieldName = (key) => {
    const own = {
      recipient: ['recipient', '收件邮箱'],
      CAPTCHA_VALIDITY_SECONDS: ['CAPTCHA Verification Validity Period', '验证码验证有效期'],
      EMAIL_CODE_SECONDS: ['Code validity period', '邮件验证码有效期'],
      EMAIL_RESEND_SECONDS: ['Resend cooldown', '重新发送间隔'],
      MFA_MAX_ATTEMPTS: ['Attempts per sign-in', '每次登录最多尝试次数']
    }[key]
    const field = [...emailFields, ...Object.values(providerFields).flat()].find(([id]) => id === key)
    return own ? t(...own) : field ? t(field[1], field[2]) : key || ''
  }
  const smtpErrors = {
    'smtp-refused': t('SMTP port refused the TCP connection. Check the server or hosting network restrictions.', 'SMTP 端口拒绝 TCP 连接，请检查邮件服务器或云电脑出站限制。'),
    'smtp-connection': t('SMTP connection failed before authentication.', 'SMTP 网络连接失败，尚未完成邮件认证。'),
    'smtp-auth': t('SMTP authentication failed.', 'SMTP 账号或授权码认证失败。'),
    'smtp-dns': t('SMTP hostname lookup failed.', 'SMTP 服务器域名解析失败。'),
    'smtp-timeout': t('SMTP connection timed out.', 'SMTP 连接超时，请检查网络。'),
    'smtp-tls': t('SMTP TLS negotiation failed.', 'SMTP TLS 握手失败，请检查端口和证书。'),
    'smtp-config': t('Incomplete or invalid SMTP configuration.', 'SMTP 配置不完整或格式错误。'),
    'smtp-rejected': t('SMTP server rejected the message.', '邮件服务器拒绝发送或收件人。'),
    'smtp-unavailable': t('The mail server did not accept the message.', '邮件服务器未接受此邮件。')
  }
  const sendBindingCode = () => run(async () => {
    const mailPatch = Object.fromEntries(emailFields.filter(([key]) => Object.hasOwn(patch, key)).map(([key]) => [key, patch[key]]))
    const response = await request(url + '/email-enrollment', 'POST', { revision: data.revision, patch: mailPatch, ...(restoreRequirements ? { restore: true } : {}) })
    if (!response.ok) {
      const detail = await response.json().catch(() => null)
      setMessage({ type: 'error', text: response.status === 429 ? t('Please wait 60 seconds before resending.', '请等待60秒后重新发送。') : smtpErrors[detail?.error] || (detail?.error ? saveErrors(response, detail) : t('Email delivery failed. Check SMTP and recipient configuration.', '验证码邮件发送失败，请检查 SMTP 配置及收件邮箱。')) })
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
  // Local CAPTCHAs are tested on this page. A vendor's script never runs in
  // it: that test has a window of its own (settings/test-window.jsx), and
  // this page only asks the server how it is going.
  const beginCaptchaTest = () => {
    if (!commercialTest) return beginLocalTest()
    clearCaptchaTest()
    setTestMessage(null)
    setRecoveryProof('')
    setRecoveryCodes([])
    setTestWindow(true)
  }
  const beginLocalTest = () => run(async () => {
    clearCaptchaTest()
    setTestMessage(null)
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
      setCaptchaTest({ ...challenge, ...current })
    } catch {
      if (activeTest.current === current) {
        cancelTest()
        setTestMessage({ type: 'error', text: t('Test request failed. Check the connection.', '测试请求失败，请检查网络连接。') })
      }
    }
  })
  // Tests the settings on this page: what is typed but not saved included.
  const testMail = recipient => run(async () => {
    setMailResult({ type: 'info', text: t('Sending…', '正在发送…') })
    const draft = Object.fromEntries(smtpFields.filter(key => Object.hasOwn(patch, key)).map(key => [key, patch[key]]))
    try {
      const response = await call(url + '/smtp-test', { method: 'POST', body: { revision: data.revision, recipient, lang, ...(Object.keys(draft).length ? { patch: draft } : {}) } })
      if (response.ok) return setMailResult({ type: 'success', text: t('SMTP accepted the message. Confirm delivery in your inbox.', 'SMTP 已接受邮件，请确认实际收到。') })
      const detail = await response.json().catch(() => null)
      const seconds = Number(response.headers.get('Retry-After')) || 15
      setMailResult({ type: 'error', text: t('SMTP test failed. ', 'SMTP 测试失败：') + (response.status === 429
        ? t('Test messages are limited. Try again in ' + seconds + ' seconds.', '测试邮件发送过于频繁，请 ' + seconds + ' 秒后再试。')
        : detail?.error === 'smtp-invalid' && detail.field === 'recipient'
          ? t('Enter one valid recipient address.', '请输入一个有效的收件地址。')
          : smtpErrors[detail?.error] || saveErrors(response, detail)) })
    } catch (error) {
      setMailResult(null)
      throw error
    }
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
    call,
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
    hostJob,
    invalidTianai,
    ipSourceReady,
    lang,
    load,
    mfaEnabled,
    needsEmailProof,
    needsTotpProof,
    mailRecipient,
    mailResult,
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
    setMailRecipient,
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
    testWindow,
    totpProof,
    update,
    whitelistEnabled,
    whitelistEntries,
    write,
    writeGroup
  }
  if (ended) return <SessionEnded t={t} cause={ended === 'session' ? null : ended} dirty={dirty} home={location.pathname.replace(/\/captcha-settings\/.*$/, '') + '/'} />
  if (access?.passwordRequired && !access.passwordVerified) {
    return (
      <ConsoleGate
        t={t}
        onSessionEnd={endSession}
        onVerified={(next) => {
          setAccess(next)
          run(load)
        }}
      />
    )
  }
  return (
    <ConsoleContext.Provider value={consoleState}>
      <div className="setting-tabs-login-security console-layout">
        {modalContext}
        <PasswordDialog
          t={t}
          open={!!asking}
          onSessionEnd={endSession}
          onVerified={(next) => {
            setAccess(next)
            answer(true)
          }}
          onCancel={() => answer(false)}
        />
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
                {activeSection !== 'network' && <RepairNotice job={hostJob} host={data.host} lang={lang} onOpen={() => navigate('network')} />}
                {activeSection === 'update' && (
                  <UpdatePanel
                    lang={lang}
                    disabled={busy || dirty}
                    call={call}
                    job={hostJob}
                    onAccepted={hideRevealed}
                  />
                )}
                {activeSection === 'overview' && <><Overview data={data} t={t} navigate={navigate} /><Alert className="console-guidance" type="info" showIcon message={t('Changes apply to the next login immediately.', '保存后立即生效，下次登录采用新验证策略。')} description={t('New email and authenticator bindings require proof. Changes that lower protection, or that end existing sign-ins because they no longer meet the requirements, are confirmed first. Other changes end no session. Keep host recovery access.', '新增邮箱及身份验证器绑定须通过验证。降低防护的修改，以及会使已有登录因不符合新要求而退出的修改，保存前需先确认；其他修改不影响已有登录。请保留主机恢复权限。')} /></>}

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
              {saveBlock && <div className="console-save-reason" role="status">{saveBlock}</div>}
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
