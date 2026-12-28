// Security audit log and restoring the previous revision.
import React from 'react'
import { Alert, Button, Input, Space, Tag } from 'antd'
import { validTotpProof } from '../../../ui/security-form-fields.js'
import { eventLabel } from '../../audit-text.js'
import { useConsole } from '../context.js'

export default function AuditSection() {
  const { activeSection, auditEntries, busy, clearDraft, confirmAction, data, emailEnrollment, emailProof, emailReady, restoreRequirements, sendBindingCode, setEmailProof, setTotpProof, showAudit, t, totpProof, write } = useConsole()
  return (
    <>
      <section className="plus-security-section" hidden={activeSection !== 'audit'}>
        <div className="plus-security-heading"><h3>{t('Security audit and recovery', '安全审计与配置恢复')}</h3></div>
        <p className="plus-security-muted">{t('Saved revision', '已保存版本')}: {data.revision} · {t('Running revision', '运行版本')}: {data.runningRevision}</p>
        <Space wrap>
          <Button disabled={busy} onClick={showAudit}>{t('Recent security audit', '近期安全审计')}</Button>
          <Button danger disabled={busy || !data.hasPrevious || !!restoreRequirements} onClick={async () => { if (await confirmAction(t('Restore previous saved settings?', '恢复上一版已保存配置？'), true)) write(true) }}>{t('Restore previous', '恢复上一版')}</Button>
        </Space>
        {restoreRequirements && (
          <div className="plus-security-subsection">
            <Alert type="info" showIcon message={t('Verify the previous credentials before restoring', '恢复历史配置前请验证原绑定')} />
            {restoreRequirements.emailConfirmation && (
              <>
                <Button disabled={busy} onClick={sendBindingCode}>{t('Send binding code', '发送绑定验证码')}</Button>
                {emailEnrollment && <Input aria-label={t('Restore email binding code', '恢复邮箱绑定验证码')} value={emailProof} inputMode="numeric" maxLength={6} onChange={e => setEmailProof(e.target.value.replace(/[^0-9]/g, ''))} />}
              </>
            )}
            {restoreRequirements.totpConfirmation && <Input aria-label={t('Restore authenticator code', '恢复身份验证器验证码')} value={totpProof} inputMode="numeric" maxLength={6} onChange={e => setTotpProof(e.target.value.replace(/[^0-9]/g, ''))} />}
            <Space wrap>
              <Button type="primary" disabled={busy || (restoreRequirements.emailConfirmation && !emailReady) || (restoreRequirements.totpConfirmation && !validTotpProof(totpProof))} onClick={() => write(true)}>{t('Confirm restore', '确认恢复')}</Button>
              <Button disabled={busy} onClick={clearDraft}>{t('Cancel restore', '取消恢复')}</Button>
            </Space>
          </div>
        )}
        {auditEntries && <div className="plus-security-audit">{auditEntries.length ? auditEntries.map(entry => <div className="console-audit-row" key={entry.seq}><span><strong>{eventLabel(entry.event, t)}</strong><small>{new Date(entry.at).toLocaleString()}</small></span><Tag>#{entry.revision}</Tag></div>) : t('No audit entries', '暂无审计记录')}</div>}
      </section>
    </>
  )
}
