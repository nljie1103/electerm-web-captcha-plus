// Email, in three separate groups: the mail server, a test message, and
// email verification at sign-in. Saving or testing the server never switches
// the sign-in factor on, and switching the factor off keeps the server.
import React from 'react'
import { Alert, Button, Input, Space, Switch, Tag } from 'antd'
import { emailFields } from '../../../ui/security-form-fields.js'
import { limitDefaults, limitFields } from '../../../limits/catalog.js'
import { factorFields, smtpFields } from '../../schema.js'
import NumberField from '../number-field.jsx'
import { validNumber } from '../save-rules.js'
import { useConsole } from '../context.js'

const sendingLimits = [
  ['RL_EMAIL_IP_PER_HOUR', 'Emails per visitor an hour (0: no limit)', '单访问者每小时邮件数（0 为不限制）'],
  ['RL_EMAIL_GLOBAL_PER_HOUR', 'Emails an hour in total', '每小时邮件总数']
]
export const factorGroup = Object.freeze(['ENABLE_EMAIL_2FA', 'AUTH_EMAIL', ...factorFields, ...sendingLimits.map(([key]) => key)])
const inLimit = (key, value) => /^[0-9]{1,4}$/.test(String(value)) && Number(value) >= limitFields[key].range[0] && Number(value) <= limitFields[key].range[1]

export default function EmailSections() {
  const { activeSection, busy, data, emailEnrollment, emailProof, emailReady, mailRecipient, mailResult, needsEmailProof, patch, policy, renderField, resetField, sendBindingCode, setEmailProof, setMailRecipient, t, testMail, update, writeGroup } = useConsole()
  const hidden = activeSection !== 'mfa'
  const drafts = keys => keys.some(key => Object.hasOwn(patch, key))
  const value = key => Object.hasOwn(patch, key) ? patch[key] : data.credentialStatus?.[key]?.value ?? data.settings[key] ?? ''
  const configured = key => Object.hasOwn(patch, key) ? !!patch[key] : !!(data.credentialStatus?.[key]?.configured ?? data.settings[key])
  const on = data.policy.ENABLE_EMAIL_2FA === '1'
  const wanted = policy.ENABLE_EMAIL_2FA === '1'
  const smtpDraft = drafts(smtpFields)
  const smtpComplete = configured('SMTP_HOST') && configured('SMTP_FROM') && configured('SMTP_USER') === configured('SMTP_PASS')
  const port = String(value('SMTP_PORT') || '587')
  const factorDraft = drafts(factorGroup)
  const numbersValid = factorFields.every(key => validNumber(key, policy[key])) && sendingLimits.every(([key]) => inLimit(key, policy[key] ?? limitDefaults[key]))
  const recipient = mailRecipient ?? value('AUTH_EMAIL')
  const fields = keys => emailFields.filter(([key]) => keys.includes(key)).map(renderField)
  const codeForm = (label, action) => (
    <Space wrap>
      <Button disabled={busy} onClick={sendBindingCode}>{emailEnrollment ? t('Resend binding code', '重新发送绑定验证码') : t('Send binding code', '发送绑定验证码')}</Button>
      {emailEnrollment && <Input aria-label={t('Email binding code', '邮箱绑定验证码')} autoComplete="one-time-code" inputMode="numeric" maxLength={6} value={emailProof} disabled={busy} onChange={e => setEmailProof(e.target.value.replace(/[^0-9]/g, '').slice(0, 6))} placeholder={t('Enter six-digit code from email', '请输入邮件中的六位验证码')} />}
      {emailEnrollment && <Button type="primary" disabled={busy || !emailReady || !numbersValid} onClick={action}>{label}</Button>}
    </Space>
  )
  return (
    <>
      <section className="plus-security-section" hidden={hidden} aria-label={t('SMTP configuration', 'SMTP 配置')}>
        <div className="plus-security-heading"><h3>{t('SMTP configuration', 'SMTP 配置')}</h3><Tag color={smtpDraft ? 'orange' : smtpComplete ? 'green' : undefined}>{smtpDraft ? t('Unsaved', '未保存') : smtpComplete ? t('Saved', '已保存') : t('Incomplete', '配置不完整')}</Tag></div>
        <p className="plus-security-muted">{t('The mail server for this extension. Saving it does not switch on email verification.', '本扩展使用的邮件服务器。保存此配置不会开启邮箱二次登录验证。')}</p>
        <div className="plus-security-grid">{fields(smtpFields)}</div>
        <p className="plus-security-muted">{t('Encryption: ', '加密方式：')}<strong>{port === '465' ? t('TLS from the start (port 465)', '全程 TLS（465 端口）') : t('STARTTLS, required (port ' + port + ')', 'STARTTLS，强制加密（' + port + ' 端口）')}</strong>{t('. The server certificate is always verified. The sender may be "Name <address>".', '。始终校验服务器证书。发件人可填写为“名称 <地址>”。')}</p>
        {on && smtpDraft && <Alert type="info" showIcon message={t('Email verification at sign-in is on. New mail settings take effect only after a code sent with them has arrived; until then the current ones stay in force.', '当前已开启邮箱二次登录验证。新的邮件配置须通过其发送的验证码确认后才会生效，在此之前继续使用原配置。')} />}
        {on && smtpDraft
          ? codeForm(t('Verify and save configuration', '验证并保存配置'), () => writeGroup([...smtpFields, 'AUTH_EMAIL'], { withEmailProof: true }))
          : <Button type="primary" disabled={busy || !smtpDraft} onClick={() => writeGroup(smtpFields)}>{t('Save configuration', '保存配置')}</Button>}
      </section>

      <section className="plus-security-section" hidden={hidden} aria-label={t('SMTP test', 'SMTP 测试')}>
        <div className="plus-security-heading"><h3>{t('SMTP test', 'SMTP 测试')}</h3></div>
        <p className="plus-security-muted">{t('Sends one fixed test message with the settings above, saved or not. Works whether or not email verification is on, and changes nothing.', '使用上方配置（无论是否已保存）发送一封固定内容的测试邮件。与是否开启邮箱二次登录验证无关，也不会修改任何设置。')}</p>
        <div className="plus-security-field">
          <label htmlFor="plus-mail-recipient">{t('Test recipient', '测试收件邮箱')}</label>
          <Input id="plus-mail-recipient" type="email" autoComplete="off" maxLength={254} disabled={busy} value={recipient} onChange={e => setMailRecipient(e.target.value.trim())} placeholder="admin@example.com" />
        </div>
        <Button disabled={busy || !recipient || !smtpComplete} onClick={() => testMail(recipient)}>{t('Send SMTP test email', '发送 SMTP 测试邮件')}</Button>
        {!smtpComplete && <p className="plus-security-muted">{t('Enter the SMTP server and the sender first.', '请先填写 SMTP 服务器和发件人。')}</p>}
        {mailResult && <Alert type={mailResult.type} showIcon message={mailResult.text} />}
      </section>

      <section className="plus-security-section" hidden={hidden} aria-label={t('Email verification at sign-in', '邮箱二次登录验证')}>
        <div className="plus-security-heading">
          <h3>{t('Email verification at sign-in', '邮箱二次登录验证')}</h3>
          <Space><Tag color={on ? 'green' : undefined}>{on ? t('On', '已开启') : t('Off', '未开启')}</Tag><Switch aria-label={t('Email verification', '邮箱验证码')} checked={wanted} disabled={busy || (!wanted && (!smtpComplete || smtpDraft))} onChange={v => v === on ? resetField('ENABLE_EMAIL_2FA') : update('ENABLE_EMAIL_2FA', v ? '1' : '0')} /></Space>
        </div>
        <p className="plus-security-muted">{t('A six-digit code is sent to one fixed recipient after the password. Switching it off keeps the SMTP configuration.', '输入正确密码后，向固定收件邮箱发送六位验证码。关闭后仍保留 SMTP 配置。')}</p>
        {!on && (!smtpComplete || smtpDraft) && <Alert type="info" showIcon message={smtpDraft ? t('Save the SMTP configuration above first.', '请先保存上方的 SMTP 配置。') : t('Complete and save the SMTP configuration above first. Without it nobody could sign in.', '请先完成并保存上方的 SMTP 配置，否则将无法登录。')} />}
        <div className="plus-security-grid">
          {fields(['AUTH_EMAIL'])}
          <NumberField field="EMAIL_CODE_SECONDS" label={t('Code validity period', '邮件验证码有效期')} unit={t('seconds', '秒')} value={policy.EMAIL_CODE_SECONDS} disabled={busy} onChange={update} t={t} />
          <NumberField field="EMAIL_RESEND_SECONDS" label={t('Resend cooldown', '重新发送间隔')} unit={t('seconds', '秒')} value={policy.EMAIL_RESEND_SECONDS} disabled={busy} onChange={update} t={t} />
          <NumberField field="MFA_MAX_ATTEMPTS" label={t('Attempts per sign-in', '每次登录最多尝试次数')} unit={t('attempts', '次')} description={t('Also applies to the authenticator.', '同时适用于身份验证器。')} value={policy.MFA_MAX_ATTEMPTS} disabled={busy} onChange={update} t={t} />
          {sendingLimits.map(([key, en, cn]) => {
            const current = String(policy[key] ?? limitDefaults[key])
            const [min, max] = limitFields[key].range
            return (
              <div className="plus-security-field" key={key}>
                <label htmlFor={'plus-' + key}>{t(en, cn)}</label>
                <Input id={'plus-' + key} type="number" inputMode="numeric" min={min} max={max} status={inLimit(key, current) ? undefined : 'error'} disabled={busy} value={current} onChange={e => update(key, e.target.value)} />
                {!inLimit(key, current) && <span className="plus-security-error" role="alert">{t('Enter a whole number from ' + min + ' to ' + max + '.', '请输入 ' + min + ' 至 ' + max + ' 之间的整数。')}</span>}
              </div>
            )
          })}
        </div>
        {wanted && needsEmailProof && !smtpDraft
          ? (
              <div className="plus-security-subsection">
                <h4>{on ? t('Confirm the new recipient', '确认新的收件邮箱') : t('Verify email before enabling', '开启前验证邮箱')}</h4>
                <p>{t('A real six-digit code is sent to the recipient with the saved SMTP configuration. Email verification is switched on only after you enter it, so you cannot lock yourself out.', '使用已保存的 SMTP 配置向收件邮箱发送真实的六位验证码，验证通过后才会开启，避免因邮件不可用而无法登录。')}</p>
                {codeForm(on ? t('Confirm and save', '确认并保存') : t('Confirm and enable', '确认并开启'), () => writeGroup(factorGroup, { withEmailProof: true }))}
              </div>
            )
          : <Button type="primary" disabled={busy || !factorDraft || !numbersValid || (wanted && smtpDraft)} onClick={() => writeGroup(factorGroup)}>{t('Save email verification', '保存邮箱验证设置')}</Button>}
      </section>
    </>
  )
}
