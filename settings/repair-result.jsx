// What a proxy repair did, in words: while it runs, after it ended, and
// later, when it is a thing of the past. Shown at the top of the console
// until it is closed (RepairNotice) and in Access protection.
import React from 'react'
import { Alert, Button, Tag } from 'antd'
import { repairing } from './host-job.js'
import { phaseText, repairOutcome } from './repair-outcome.js'

const colors = { verified: 'green', partial: 'orange', unconfirmed: 'orange', lost: 'red', changed: 'orange', unrecorded: 'orange', restored: 'default', off: 'default' }

export function RepairOutcome({ agent, lang, action, closable, onClose }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  const { type, title, now, lines } = repairOutcome(agent, t, lang)
  const details = (
    <>
      {now && <div data-repair-now={now.state}><Tag color={colors[now.state]} className="console-repair-now">{now.text}</Tag></div>}
      {lines.map(line => <div key={line}>{line}</div>)}
      {action}
    </>
  )
  return <Alert className="console-repair-result" data-repair-result={type} type={type} showIcon closable={closable} onClose={onClose} message={title} description={details} />
}

export function RepairProgress({ agent, lang }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  return <Alert type="info" showIcon message={agent.phase ? t('Proxy repair: ', '代理修复：') + phaseText(agent.phase, t) : t('Repair queued', '修复任务已提交')} description={t('It runs on the host and goes on without this page. Electerm restarts, and a second time if the check fails and the change is undone; each restart signs you out. Do not submit another repair.', '任务在宿主上执行，不依赖本页面。期间 Electerm 会重启；若验证未通过，撤销修改时会再重启一次，每次重启都需要重新登录。请勿重复提交。')} />
}

// Above every page of the console: this deployment's repair, while it runs
// and once after it ended.
export function RepairNotice({ job, host, lang, onOpen }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  if (!job.announce) return null
  const deployment = host?.mode === 'docker'
    ? 'Docker' + (host.service ? ' · ' + host.service : '') + (host.compose ? ' · ' + host.compose : '')
    : t('Source installation', '源码部署')
  return (
    <section className="console-repair-notice" aria-label={t('Result of the proxy repair', '代理修复结果')}>
      <div className="plus-security-muted">{t('This deployment: ', '本部署：')}{deployment}{' · ' + window.location.hostname}</div>
      {repairing(job.agent)
        ? <RepairProgress agent={job.agent} lang={lang} />
        : <RepairOutcome agent={job.agent} lang={lang} closable onClose={job.close} action={onOpen && <Button size="small" onClick={onOpen}>{t('Open Access protection', '打开访问防护')}</Button>} />}
    </section>
  )
}
