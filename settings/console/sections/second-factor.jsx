// Second factor: email codes, authenticator (TOTP) and recovery codes.
import React from 'react'
import { Alert, Button, Input, QRCode, Radio, Space, Switch, Tag } from 'antd'
import { Secret } from 'otpauth'
import { newTotpSuffix } from '../../totp-label.js'
import { emailFields, validTotpProof } from '../../../ui/security-form-fields.js'
import { useConsole } from '../context.js'

export default function SecondFactorSection() {
  const { activeSection, bothFactors, busy, canSave, confirmAction, data, dirty, emailEnrollment, emailProof, enrollmentName, enrollmentUri, generateRecovery, hideRevealed, mfaEnabled, needsEmailProof, needsTotpProof, password, patch, policy, recoveryCodes, recoveryProof, renderField, renderReveal, resetField, revealed, sendBindingCode, setChooseMfa, setEmailProof, setEnrollmentSuffix, setPatch, setRecoveryProof, setShowManualSecret, setTotpProof, showManualSecret, t, testMail, totpProof, update, write } = useConsole()
  return (
    <>
      <section className="plus-security-section" hidden={activeSection !== 'mfa'}>
        <div className="plus-security-heading">
          <h3>{t('Two-factor authentication', '二次身份验证')}</h3>
          <Switch
            aria-label={t('Enable two-factor authentication', '启用二次验证')}
            checked={mfaEnabled}
            disabled={busy}
            onChange={(v) => {
              setChooseMfa(v)
              if (!v) {
                update('ENABLE_EMAIL_2FA', '0')
                update('ENABLE_TOTP', '0')
                resetField('TOTP_SECRET')
                hideRevealed()
                setTotpProof('')
                setShowManualSecret(false)
              }
            }}
          />
        </div>
        {!mfaEnabled && <p className="plus-security-muted">{t('Disabled. Only password and selected CAPTCHA are required.', '已关闭二次验证，仅需密码及所选人机验证码。')}</p>}
        {mfaEnabled && (
          <>
            <div className="plus-security-toggle"><span>{t('Email verification', '邮箱验证码')}</span><Switch aria-label={t('Email verification', '邮箱验证码')} checked={policy.ENABLE_EMAIL_2FA === '1'} disabled={busy} onChange={v => update('ENABLE_EMAIL_2FA', v ? '1' : '0')} /></div>
            <div className="plus-security-toggle">
              <span>{t('Authenticator (TOTP)', '身份验证器（TOTP）')}</span>
              <Switch
                aria-label={t('Authenticator (TOTP)', '身份验证器（TOTP）')}
                checked={policy.ENABLE_TOTP === '1'}
                disabled={busy}
                onChange={(v) => {
                  update('ENABLE_TOTP', v ? '1' : '0')
                  if (!v) {
                    resetField('TOTP_SECRET')
                    setTotpProof('')
                    setShowManualSecret(false)
                  }
                }}
              />
            </div>
            {mfaEnabled && policy.ENABLE_EMAIL_2FA !== '1' && policy.ENABLE_TOTP !== '1' && <Alert type="warning" message={t('Choose at least one verification method.', '请至少选择一种二次验证方式。')} />}
            {bothFactors && (
              <div className="plus-security-subsection">
                <h4>{t('Verification strategy', '二次验证策略')}</h4>
                <Radio.Group disabled={busy} value={policy.MFA_MODE || 'all'} onChange={e => update('MFA_MODE', e.target.value)}>
                  <Radio value="all">{t('Require both', '两种都要通过')}</Radio>
                  <Radio value="any">{t('User chooses either', '任选一种通过')}</Radio>
                </Radio.Group>
                {policy.MFA_MODE === 'any' && <Alert type="warning" message={t('The weaker factor determines security.', '任选模式的安全性取决于较弱的验证方式。')} />}
              </div>
            )}
          </>
        )}
      </section>
      <section className="plus-security-section" hidden={activeSection !== 'mfa'}>
        <div className="plus-security-heading"><h3>{t('Email configuration', '邮箱与 SMTP 配置')}</h3><Tag>{policy.ENABLE_EMAIL_2FA === '1' ? t('Enabled', '已选择启用') : t('Off', '未启用')}</Tag></div>
        <p className="plus-security-muted">{t('Use STARTTLS on port 587 or TLS on port 465.', '使用 587 端口的 STARTTLS 或 465 端口的 TLS，收件邮箱为管理员固定地址。')}</p>
        <div className="plus-security-grid">{emailFields.map(renderField)}</div>
        {needsEmailProof && (
          <div className="plus-security-subsection">
            <h4>{t('Verify email before enabling', '首次绑定 / 更换邮箱验证')}</h4>
            <p>{t('A real six-digit code is sent to the configured recipient using the current SMTP draft. Enter it before saving.', '使用当前 SMTP 配置向收件邮箱发送真实六位验证码，验证通过后才能启用或更换邮箱。')}</p>
            <Button disabled={busy || !password} onClick={sendBindingCode}>{emailEnrollment ? t('Resend binding code', '重新发送绑定验证码') : t('Send binding code', '发送绑定验证码')}</Button>
            {emailEnrollment && (
              <>
                <Input aria-label={t('Email binding code', '邮箱绑定验证码')} autoComplete="one-time-code" inputMode="numeric" maxLength={6} value={emailProof} disabled={busy} onChange={e => setEmailProof(e.target.value.replace(/[^0-9]/g, '').slice(0, 6))} placeholder={t('Enter six-digit code from email', '请输入邮件中的六位验证码')} />
                <Button type="primary" disabled={!canSave} onClick={() => write(false)}>{t('Confirm email binding and save', '确认邮箱绑定并保存')}</Button>
              </>
            )}
          </div>
        )}
        <Button disabled={busy || dirty || !password} onClick={testMail}>{t('Send SMTP test email', '发送 SMTP 测试邮件')}</Button>
      </section>
      <section className="plus-security-section" hidden={activeSection !== 'mfa'}>
        <div className="plus-security-heading"><h3>{t('Authenticator enrollment', '身份验证器绑定')}</h3><Tag>{data.configuredSecrets.TOTP_SECRET || data.policy.ENABLE_TOTP === '1' ? t('Existing configuration', '已有配置') : t('Not enrolled', '未绑定')}</Tag></div>
        <p className="plus-security-muted">{t('Generate a new secret, scan with an authenticator app, enter the current code, then confirm and save.', '生成密钥后使用身份验证器扫码，再输入当前六位动态验证码，确认并保存。')}</p>
        {data.credentialStatus?.TOTP_SECRET?.configured && (
          <div className="plus-security-field">
            <label>{t('Existing authenticator secret', '已绑定的身份验证器密钥')}</label>
            <Input readOnly autoComplete="off" aria-label="TOTP_SECRET" value={revealed?.field === 'TOTP_SECRET' ? revealed.value : t('Configured (hidden)', '已配置（隐藏）')} />
            {renderReveal('TOTP_SECRET')}
          </div>
        )}
        <Space wrap>
          <Button
            disabled={busy}
            onClick={async () => {
              if (data.policy.ENABLE_TOTP === '1' && !await confirmAction(t('Replace the existing authenticator? Keep it until the new binding is verified.', '更换已有身份验证器？请在新绑定验证成功之前保留原绑定。'))) return
              hideRevealed()
              setTotpProof('')
              setShowManualSecret(false)
              setEnrollmentSuffix(newTotpSuffix())
              setPatch(previous => ({ ...previous, ENABLE_TOTP: '1', TOTP_SECRET: new Secret({ size: 20 }).base32 }))
            }}
          >{enrollmentUri ? t('Regenerate QR code', '重新生成二维码') : t('Generate enrollment QR code', '生成绑定二维码')}
          </Button>
          <Button disabled={busy} onClick={() => setShowManualSecret(v => !v)}>{t('Manual secret entry', '手动输入密钥')}</Button>
        </Space>
        {showManualSecret && (
          <div className="plus-security-field">
            <label htmlFor="plus-manual-totp">{t('Authenticator Base32 secret', '身份验证器 Base32 密钥')}</label>
            <Input.Password
              id="plus-manual-totp"
              aria-label={t('Authenticator Base32 secret', '身份验证器 Base32 密钥')}
              autoComplete="new-password"
              value={patch.TOTP_SECRET || ''}
              disabled={busy}
              onChange={(e) => {
                hideRevealed()
                setTotpProof('')
                setEnrollmentSuffix(newTotpSuffix())
                setPatch(previous => ({ ...previous, ENABLE_TOTP: '1', TOTP_SECRET: e.target.value.trim().toUpperCase() }))
              }}
              placeholder={t('Enter a Base32 secret (at least 20 random bytes)', '请输入 Base32 密钥（至少20字节随机数据）')}
            />
          </div>
        )}
        {needsTotpProof && (
          <div className="plus-security-enrollment">
            {enrollmentUri && <div className="plus-security-qr"><h4>{t('1. Scan the QR code', '1. 扫描绑定二维码')}</h4><QRCode value={enrollmentUri} bgColor="#fff" color="#111" size={200} /><p className="plus-security-muted" data-testid="totp-enrollment-name" style={{ overflowWrap: 'anywhere' }}>{enrollmentName}</p></div>}
            <div className="plus-security-enroll-form">
              <h4>{t('Confirm your authenticator', '输入动态验证码并确认绑定')}</h4>
              <p className="plus-security-muted">{t('Enter the current six-digit code from your authenticator.', '请输入扫码后身份验证器显示的当前六位验证码。')}</p>
              <Input aria-label={t('Six-digit authenticator code', '六位动态验证码')} autoComplete="one-time-code" inputMode="numeric" maxLength={6} value={totpProof} disabled={busy} onChange={e => setTotpProof(e.target.value.replace(/[^0-9]/g, '').slice(0, 6))} placeholder={t('Enter six-digit code', '请输入六位动态验证码')} />
              <Space wrap>
                <Button type="primary" disabled={!canSave} onClick={() => write(false)}>{t('Confirm enrollment and save', '确认绑定并保存')}</Button>
                <Button
                  disabled={busy}
                  onClick={() => {
                    resetField('TOTP_SECRET')
                    resetField('ENABLE_TOTP')
                    setTotpProof('')
                    setShowManualSecret(false)
                  }}
                >{t('Cancel enrollment', '取消绑定')}
                </Button>
              </Space>
              <p className="plus-security-muted">{t('This saves all pending changes. The server verifies the code; the next login uses the new policy.', '此操作保存所有待保存修改，动态验证码由服务器校验，保存成功后下次登录立即生效。')}</p>
            </div>
          </div>
        )}
      </section>
      <section className="plus-security-section" hidden={activeSection !== 'mfa'}>
        <div className="plus-security-heading"><h3>{t('Recovery codes', '一次性恢复码')}</h3><Tag>{data.recoveryCount} {t('unused', '个未使用')}</Tag></div>
        <p className="plus-security-muted">{t('Available after TOTP is active. Replacing codes invalidates the old ones.', '身份验证器绑定生效后可生成，替换会使旧恢复码失效。')}</p>
        {data.policy.ENABLE_TOTP === '1' && <Input aria-label={t('Current authenticator code', '当前身份验证器动态码')} value={recoveryProof} inputMode="numeric" maxLength={6} onChange={e => setRecoveryProof(e.target.value)} />}
        <Button disabled={busy || data.restartRequired || data.policy.ENABLE_TOTP !== '1' || dirty || !password || !validTotpProof(recoveryProof)} onClick={generateRecovery}>{t('Generate / replace recovery codes', '生成 / 替换恢复码')}</Button>
        {recoveryCodes.length > 0 && <Alert type="warning" message={t('Copy these codes now; shown once and each works once.', '请立即保存恢复码，仅展示一次，每个仅可使用一次。')} description={<pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{recoveryCodes.join(String.fromCharCode(10))}</pre>} />}
      </section>
    </>
  )
}
